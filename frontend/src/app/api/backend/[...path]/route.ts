import { NextRequest, NextResponse } from "next/server";

export const runtime = "nodejs";
export const dynamic = "force-dynamic";
// Free-tier backends (for example Render) sleep when idle and need ~30-60 s to
// wake up, so allow the proxy to wait long enough for the first request.
export const maxDuration = 60;
const UPSTREAM_TIMEOUT_MS = 55_000;

type RouteContext = { params: Promise<{ path: string[] }> };

// Best-effort per-process protection for the public demo proxy. This is not a
// distributed rate limiter; use a shared gateway/Redis limiter before customer use.
// Reads (history, traces, scenario details) are cheap and one page view makes several;
// writes start simulations or LLM jobs, so they get the tight budget.
const WINDOW_MS = 60_000;
const LIMITS = { read: 240, write: 30 } as const;
type Bucket = keyof typeof LIMITS;
const requestWindows = new Map<string, { startedAt: number; count: number }>();

const SINGLE_SEGMENT_ENDPOINTS = new Set(["health", "scenarios", "policies", "runs", "experiments", "jobs"]);
const SCENARIO_ID = /^[a-z0-9_-]{1,100}$/i;
const UUID = /^[0-9a-f-]{36}$/i;

function getClientKey(request: NextRequest) {
  // Vercel supplies this header. Treat it only as a rate-limit hint, never as auth.
  return request.headers.get("x-forwarded-for")?.split(",")[0]?.trim() || "unknown-client";
}

function isRateLimited(request: NextRequest, bucket: Bucket) {
  const now = Date.now();
  const key = `${bucket}:${getClientKey(request)}`;
  const current = requestWindows.get(key);
  if (!current || now - current.startedAt >= WINDOW_MS) {
    requestWindows.set(key, { startedAt: now, count: 1 });
    if (requestWindows.size > 2_000) {
      for (const [candidate, value] of requestWindows) {
        if (now - value.startedAt >= WINDOW_MS) requestWindows.delete(candidate);
      }
    }
    return false;
  }
  current.count += 1;
  return current.count > LIMITS[bucket];
}

function isAllowedPath(path: string[]) {
  if (path.length === 1) return SINGLE_SEGMENT_ENDPOINTS.has(path[0]);
  if (path.length !== 2) return false;
  // GET /scenarios/{id} (and POST /scenarios/preview), /jobs/{id}, /experiments/{id}, /runs/{id}
  if (path[0] === "scenarios") return SCENARIO_ID.test(path[1]);
  return ["jobs", "experiments", "runs"].includes(path[0]) && UUID.test(path[1]);
}

function isPolling(path: string[]) {
  return path[0] === "health" || (path[0] === "jobs" && path.length === 2);
}

async function proxy(request: NextRequest, context: RouteContext) {
  const { path } = await context.params;
  // Health checks and job polling are exempt so pollers cannot lock users out;
  // the backend itself caps how many jobs and LLM requests can exist.
  if (!isPolling(path) && isRateLimited(request, request.method === "GET" ? "read" : "write")) {
    return NextResponse.json(
      { detail: "Too many requests. Please wait a minute and try again." },
      { status: 429, headers: { "Retry-After": "60" } },
    );
  }

  const baseUrl = process.env.RETRYGUARD_API_URL?.replace(/\/+$/, "");
  // The backend enforces the key in production (it fails closed without one), so the
  // proxy attaches it only when configured. Local development can run key-free.
  const apiKey = process.env.RETRYGUARD_API_KEY;

  if (!baseUrl) {
    return NextResponse.json(
      {
        detail:
          "The RetryGuard API is not configured. Set RETRYGUARD_API_URL and RETRYGUARD_API_KEY in the frontend hosting environment.",
        code: "not_configured",
      },
      { status: 503 },
    );
  }

  if (!isAllowedPath(path)) {
    return NextResponse.json({ detail: "Endpoint not found." }, { status: 404 });
  }
  const encodedPath = path.map((part) => encodeURIComponent(part)).join("/");
  const target = new URL(`${baseUrl}/${encodedPath}`);
  target.search = request.nextUrl.search;

  const headers = new Headers({ Accept: request.headers.get("accept") ?? "application/json" });
  if (apiKey) headers.set("X-API-Key", apiKey);
  const contentType = request.headers.get("content-type");
  if (contentType) headers.set("Content-Type", contentType);

  let body: string | undefined;
  if (request.method === "POST") {
    body = await request.text();
    if (body && body.length > 32_768) {
      return NextResponse.json({ detail: "Request body is too large." }, { status: 413 });
    }
  }

  try {
    const upstream = await fetch(target, {
      method: request.method,
      headers,
      body,
      cache: "no-store",
      signal: AbortSignal.timeout(UPSTREAM_TIMEOUT_MS),
    });
    const responseHeaders = new Headers();
    const upstreamType = upstream.headers.get("content-type");
    if (upstreamType) responseHeaders.set("content-type", upstreamType);
    responseHeaders.set("Cache-Control", "no-store");
    return new Response(upstream.body, {
      status: upstream.status,
      headers: responseHeaders,
    });
  } catch {
    return NextResponse.json(
      {
        detail: "The RetryGuard API could not be reached. It may still be waking up; please retry in a moment.",
        code: "unreachable",
      },
      { status: 502 },
    );
  }
}

export { proxy as GET, proxy as POST };
