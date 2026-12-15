export const POLICIES = [
  { id: "none", label: "No recovery", note: "Fail fast", agent: "simulated" },
  { id: "retry", label: "Blind retry", note: "Retry on error", agent: "simulated" },
  { id: "state_aware", label: "State-aware", note: "Check ledger, then retry", agent: "simulated" },
  { id: "llm", label: "LLM agent", note: "Model decides recovery", agent: "llm" },
  { id: "llm_state_aware", label: "LLM + ledger", note: "Model can check state", agent: "llm" },
] as const;

export function prettyPolicy(policy: string) {
  return POLICIES.find((item) => item.id === policy)?.label ?? policy.replaceAll("_", " ");
}

export async function readJson(response: Response): Promise<Record<string, unknown>> {
  try {
    return (await response.json()) as Record<string, unknown>;
  } catch {
    return {};
  }
}

export function errorDetail(payload: Record<string, unknown>, fallback: string) {
  const detail = payload.detail;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const entry = item as { msg?: string; loc?: Array<string | number> };
        const where = entry.loc?.filter((part) => part !== "body").join(" › ");
        return `${where ? `${where}: ` : ""}${(entry.msg ?? "Invalid input").replace(/^Value error, /, "")}`;
      })
      .join("; ");
  }
  return fallback;
}

export function timeAgo(iso: string | null) {
  if (!iso) return "";
  const seconds = Math.max(0, (Date.now() - new Date(iso).getTime()) / 1000);
  if (seconds < 60) return "just now";
  if (seconds < 3600) return `${Math.floor(seconds / 60)} min ago`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)} h ago`;
  return new Date(iso).toLocaleDateString();
}
