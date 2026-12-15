import json

import httpx
import pytest

from retryguard.agents.llm_client import (
    LLMBudgetExceeded,
    LLMError,
    OpenAICompatibleClient,
    RateLimiter,
    llm_settings,
)


def _ok_payload():
    return {
        "choices": [{"message": {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function",
                            "function": {"name": "charge_payment", "arguments": "{\"amount\": 5}"}}],
        }}],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
    }


def _client(handler, sleeps=None, **kwargs):
    return OpenAICompatibleClient(
        provider="test", base_url="https://llm.test/v1", api_key="k", model="m",
        limiter=RateLimiter(rpm=100, daily_limit=100),
        transport=httpx.MockTransport(handler),
        sleep=(sleeps.append if sleeps is not None else (lambda _s: None)),
        **kwargs,
    )


def test_parses_tool_calls_and_usage_and_sends_openai_shape():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        seen["auth"] = request.headers["authorization"]
        return httpx.Response(200, json=_ok_payload())

    response = _client(handler).complete([{"role": "user", "content": "hi"}], [], seed=3)
    assert response.tool_calls[0].name == "charge_payment"
    assert json.loads(response.tool_calls[0].arguments) == {"amount": 5}
    assert response.usage["total_tokens"] == 15
    assert seen["auth"] == "Bearer k"
    assert seen["body"]["seed"] == 3 and seen["body"]["tool_choice"] == "auto"


def test_seed_can_be_omitted_for_strict_providers():
    seen = {}

    def handler(request):
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json=_ok_payload())

    _client(handler, send_seed=False).complete([], [], seed=3)
    assert "seed" not in seen["body"]


def test_retries_after_429_using_retry_after_header():
    calls, sleeps = [], []

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, headers={"retry-after": "2"}, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json=_ok_payload())

    _client(handler, sleeps).complete([], [])
    assert len(calls) == 2 and sleeps == [2.0]


def test_http_errors_raise_llm_error_with_provider_message():
    def handler(request):
        return httpx.Response(401, json={"error": {"message": "Invalid API Key"}})

    with pytest.raises(LLMError, match="Invalid API Key"):
        _client(handler).complete([], [])


def test_daily_budget_is_enforced():
    limiter = RateLimiter(rpm=100, daily_limit=2)
    limiter.acquire()
    limiter.acquire()
    with pytest.raises(LLMBudgetExceeded):
        limiter.acquire()


def test_rpm_window_waits_instead_of_bursting():
    now = [0.0]
    sleeps = []

    def sleep(seconds):
        sleeps.append(seconds)
        now[0] += seconds

    limiter = RateLimiter(rpm=2, daily_limit=10, clock=lambda: now[0], sleep=sleep)
    limiter.acquire()
    limiter.acquire()
    limiter.acquire()  # third call in the same minute must wait ~60 s
    assert sleeps and 59 < sleeps[0] <= 61


def test_provider_is_auto_detected_from_available_key(monkeypatch):
    for name in ["RETRYGUARD_LLM_PROVIDER", "GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY",
                 "RETRYGUARD_LLM_MODEL", "RETRYGUARD_LLM_BASE_URL", "RETRYGUARD_LLM_API_KEY"]:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "g")
    settings = llm_settings()
    assert settings["provider"] == "gemini"
    assert settings["send_seed"] is False
    monkeypatch.setenv("RETRYGUARD_LLM_MODEL", "custom-model")
    assert llm_settings()["model"] == "custom-model"
