"""Minimal OpenAI-compatible chat client for free LLM providers.

Groq, Google Gemini and OpenRouter all expose an OpenAI-compatible
``/chat/completions`` endpoint with tool calling, so one small client covers
them. Free tiers are tightly rate limited, so the client enforces a
requests-per-minute window and a daily request budget, and honours
``Retry-After`` on HTTP 429.
"""
from __future__ import annotations

import json
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Callable, Protocol

import httpx

PROVIDERS: dict[str, dict[str, str]] = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "key_env": "GROQ_API_KEY",
        "model": "openai/gpt-oss-20b",
    },
    "gemini": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "key_env": "GEMINI_API_KEY",
        "model": "gemini-flash-lite-latest",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "key_env": "OPENROUTER_API_KEY",
        "model": "openai/gpt-oss-20b:free",
    },
    "custom": {
        "base_url": "",
        "key_env": "RETRYGUARD_LLM_API_KEY",
        "model": "",
    },
}


class LLMError(RuntimeError):
    """The provider failed or returned something unusable."""


class LLMBudgetExceeded(LLMError):
    """The configured daily request budget is used up."""


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: str  # raw JSON string, exactly as the model produced it


@dataclass
class LLMResponse:
    content: str
    tool_calls: list[ToolCall]
    raw_message: dict[str, Any]
    usage: dict[str, int] = field(default_factory=dict)
    latency_ms: float = 0.0


class LLMClient(Protocol):
    model: str
    provider: str

    def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, seed: int | None = None
    ) -> LLMResponse: ...


class RateLimiter:
    """Sliding one-minute window plus a per-day request budget (thread-safe)."""

    def __init__(self, rpm: int, daily_limit: int, clock: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep):
        self.rpm = max(1, rpm)
        self.daily_limit = max(0, daily_limit)
        self._clock = clock
        self._sleep = sleep
        self._window: deque[float] = deque()
        self._day = date.today()
        self._used_today = 0
        self._lock = threading.Lock()

    @property
    def remaining_today(self) -> int:
        with self._lock:
            self._roll_day()
            return max(0, self.daily_limit - self._used_today)

    def _roll_day(self) -> None:
        today = date.today()
        if today != self._day:
            self._day, self._used_today = today, 0

    def acquire(self) -> None:
        with self._lock:
            self._roll_day()
            if self._used_today >= self.daily_limit:
                raise LLMBudgetExceeded(
                    "The daily LLM request budget for this demo is used up. It resets at midnight (server time)."
                )
            now = self._clock()
            while self._window and now - self._window[0] >= 60:
                self._window.popleft()
            if len(self._window) >= self.rpm:
                wait = 60 - (now - self._window[0]) + 0.05
                self._sleep(max(0.0, wait))
                now = self._clock()
                while self._window and now - self._window[0] >= 60:
                    self._window.popleft()
            self._window.append(now)
            self._used_today += 1


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        provider: str,
        base_url: str,
        api_key: str,
        model: str,
        limiter: RateLimiter,
        timeout_s: float = 45.0,
        max_429_retries: int = 3,
        send_seed: bool = True,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self.provider = provider
        self.model = model
        self.limiter = limiter
        self.send_seed = send_seed
        self.max_429_retries = max_429_retries
        self._sleep = sleep
        self._http = httpx.Client(
            base_url=base_url.rstrip("/"),
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            timeout=timeout_s,
            transport=transport,
        )

    def complete(
        self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *, seed: int | None = None
    ) -> LLMResponse:
        body: dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "tools": tools,
            "tool_choice": "auto",
            "temperature": 0.2,
        }
        if seed is not None and self.send_seed:
            body["seed"] = seed

        for attempt in range(self.max_429_retries + 1):
            self.limiter.acquire()
            started = time.perf_counter()
            try:
                response = self._http.post("/chat/completions", json=body)
            except httpx.HTTPError as exc:
                raise LLMError(f"{self.provider} request failed: {exc.__class__.__name__}") from exc
            latency_ms = (time.perf_counter() - started) * 1000
            if response.status_code == 429 and attempt < self.max_429_retries:
                retry_after = _retry_after_seconds(response)
                self._sleep(min(retry_after, 30.0))
                continue
            if response.status_code >= 400:
                raise LLMError(f"{self.provider} returned HTTP {response.status_code}: {_error_text(response)}")
            return _parse_response(response.json(), latency_ms)
        raise LLMError(f"{self.provider} kept rate-limiting the request (HTTP 429).")


def _retry_after_seconds(response: httpx.Response) -> float:
    try:
        return max(1.0, float(response.headers.get("retry-after", "5")))
    except ValueError:
        return 5.0


def _error_text(response: httpx.Response) -> str:
    try:
        payload = response.json()
        error = payload.get("error", payload)
        message = error.get("message") if isinstance(error, dict) else str(error)
        return str(message)[:300]
    except (ValueError, AttributeError):
        return response.text[:300]


def _parse_response(payload: dict[str, Any], latency_ms: float) -> LLMResponse:
    try:
        message = payload["choices"][0]["message"]
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("Provider response had no choices[0].message") from exc
    calls = []
    for index, call in enumerate(message.get("tool_calls") or []):
        function = call.get("function") or {}
        arguments = function.get("arguments", "{}")
        if not isinstance(arguments, str):
            arguments = json.dumps(arguments)
        calls.append(ToolCall(id=call.get("id") or f"call_{index}", name=function.get("name", ""), arguments=arguments))
    usage = payload.get("usage") or {}
    return LLMResponse(
        content=message.get("content") or "",
        tool_calls=calls,
        raw_message={k: v for k, v in message.items() if k in {"role", "content", "tool_calls"}},
        usage={k: int(v) for k, v in usage.items() if isinstance(v, (int, float)) and k.endswith("tokens")},
        latency_ms=latency_ms,
    )


class ScriptedClient:
    """Offline client that replays a fixed list of responses.

    Used by tests, and useful for reproducing a recorded agent behaviour without
    spending API quota.
    """

    provider = "scripted"

    def __init__(self, responses: list[LLMResponse], model: str = "scripted-agent"):
        self.model = model
        self._responses = list(responses)
        self.calls: list[list[dict[str, Any]]] = []

    def complete(self, messages, tools, *, seed=None) -> LLMResponse:  # noqa: ANN001 - protocol
        self.calls.append(json.loads(json.dumps(messages)))
        if not self._responses:
            return LLMResponse(content="Done.", tool_calls=[], raw_message={"role": "assistant", "content": "Done."})
        return self._responses.pop(0)


def scripted_call(name: str, **arguments: Any) -> LLMResponse:
    """Helper to build a scripted response that makes one tool call."""
    call = ToolCall(id=f"call_{name}_{time.perf_counter_ns()}", name=name, arguments=json.dumps(arguments))
    return LLMResponse(
        content="",
        tool_calls=[call],
        raw_message={
            "role": "assistant",
            "content": "",
            "tool_calls": [{"id": call.id, "type": "function", "function": {"name": name, "arguments": call.arguments}}],
        },
    )


_default_client: LLMClient | None = None
_default_client_lock = threading.Lock()


def llm_settings() -> dict[str, Any]:
    """Resolve the provider from the environment without exposing secrets."""
    provider = os.getenv("RETRYGUARD_LLM_PROVIDER", "").strip().lower()
    if not provider:
        provider = next((name for name, cfg in PROVIDERS.items() if os.getenv(cfg["key_env"])), "groq")
    if provider not in PROVIDERS:
        raise LLMError(f"Unknown RETRYGUARD_LLM_PROVIDER '{provider}'. Choose from {', '.join(PROVIDERS)}.")
    cfg = PROVIDERS[provider]
    return {
        "provider": provider,
        "base_url": os.getenv("RETRYGUARD_LLM_BASE_URL") or cfg["base_url"],
        "model": os.getenv("RETRYGUARD_LLM_MODEL") or cfg["model"],
        "api_key": os.getenv(cfg["key_env"]) or os.getenv("RETRYGUARD_LLM_API_KEY") or "",
        "rpm": int(os.getenv("RETRYGUARD_LLM_RPM", "10")),
        "daily_requests": int(os.getenv("RETRYGUARD_LLM_DAILY_REQUESTS", "90")),
        # Gemini's compatibility layer is the least tolerant of optional params.
        "send_seed": provider != "gemini",
    }


def llm_status() -> dict[str, Any]:
    settings = llm_settings()
    configured = bool(settings["api_key"] and settings["base_url"] and settings["model"])
    status = {"configured": configured, "provider": settings["provider"], "model": settings["model"]}
    if configured and _default_client is not None and hasattr(_default_client, "limiter"):
        status["remaining_requests_today"] = _default_client.limiter.remaining_today  # type: ignore[attr-defined]
    return status


def get_default_client() -> LLMClient:
    global _default_client
    with _default_client_lock:
        if _default_client is None:
            settings = llm_settings()
            if not (settings["api_key"] and settings["base_url"] and settings["model"]):
                raise LLMError(
                    "LLM mode is not configured. Set GROQ_API_KEY (free at console.groq.com), "
                    "GEMINI_API_KEY or OPENROUTER_API_KEY on the API server."
                )
            _default_client = OpenAICompatibleClient(
                provider=settings["provider"],
                base_url=settings["base_url"],
                api_key=settings["api_key"],
                model=settings["model"],
                limiter=RateLimiter(settings["rpm"], settings["daily_requests"]),
                send_seed=settings["send_seed"],
            )
        return _default_client


def reset_default_client() -> None:
    """For tests: forget the cached client so env changes take effect."""
    global _default_client
    with _default_client_lock:
        _default_client = None
