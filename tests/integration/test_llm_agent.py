import json
from pathlib import Path

import pytest

from retryguard.agents.llm_agent import LEDGER_TOOL
from retryguard.agents.llm_client import LLMResponse, ScriptedClient, scripted_call
from retryguard.models import EventType
from retryguard.runner.engine import run_scenario
from retryguard.scenarios import load_scenarios

ROOT = Path(__file__).resolve().parents[2]
PAYMENT = {"order_id": "order-1", "amount": 49.99, "operation_id": "charge-order-1"}


@pytest.fixture(scope="module")
def payment():
    return load_scenarios(ROOT / "scenarios")["payment_timeout_after_commit"]


def done():
    return LLMResponse(content="All steps completed.", tool_calls=[],
                       raw_message={"role": "assistant", "content": "All steps completed."},
                       usage={"total_tokens": 10})


def test_naive_llm_that_retries_double_charges(payment):
    client = ScriptedClient([
        scripted_call("validate_order", order_id="order-1"),
        scripted_call("charge_payment", **PAYMENT),   # times out after the charge is captured
        scripted_call("charge_payment", **PAYMENT),   # the model decides to retry
        scripted_call("send_notification", operation_id="receipt-order-1"),
        scripted_call("mark_complete"),
        done(),
    ])
    result = run_scenario(payment, "llm", llm_client=client)
    assert result.agent == "llm" and result.model == "scripted/scripted-agent"
    assert result.success
    assert result.final_state["total_charged"] == pytest.approx(99.98)
    assert {v["invariant_id"] for v in result.invariant_violations} >= {"single-charge", "charged-exact-amount"}
    assert result.retries == 1
    recovery = [e for e in result.events if e.event_type == EventType.RECOVERY]
    assert recovery[0].details == {"action": "retry", "decided_by": "llm", "attempt": 2}
    assert result.llm_usage["llm_calls"] == 6


def test_ledger_aware_llm_checks_state_and_charges_once(payment):
    client = ScriptedClient([
        scripted_call("validate_order", order_id="order-1"),
        scripted_call("charge_payment", **PAYMENT),
        scripted_call(LEDGER_TOOL, operation_id="charge-order-1"),
        scripted_call("send_notification", operation_id="receipt-order-1"),
        scripted_call("mark_complete"),
        done(),
    ])
    result = run_scenario(payment, "llm_state_aware", llm_client=client)
    assert result.success and not result.invariant_violations
    assert result.final_state["total_charged"] == pytest.approx(49.99)
    check = next(e for e in result.events if e.event_type == EventType.RECOVERY)
    assert check.details["action"] == "check_state" and check.details["operation_already_applied"] is True
    # The model saw the ledger answer.
    tool_messages = [m for m in client.calls[-1] if m["role"] == "tool"]
    assert json.loads(tool_messages[2]["content"]) == {"operation_id": "charge-order-1", "applied": True}


def test_prompts_and_tools_differ_only_by_ledger_guidance(payment):
    naive, aware = ScriptedClient([done()]), ScriptedClient([done()])
    run_scenario(payment, "llm", llm_client=naive)
    run_scenario(payment, "llm_state_aware", llm_client=aware)
    naive_system, aware_system = naive.calls[0][0]["content"], aware.calls[0][0]["content"]
    assert LEDGER_TOOL not in naive_system and LEDGER_TOOL in aware_system
    work_order = naive.calls[0][1]["content"]
    assert 'charge_payment(order_id="order-1", amount=49.99, operation_id="charge-order-1")' in work_order
    assert "timeout" not in work_order.lower()  # the fault is never revealed


def test_model_that_stops_early_is_not_a_success(payment):
    result = run_scenario(payment, "llm", llm_client=ScriptedClient([done()]))
    assert not result.success


def test_naive_policy_cannot_use_the_ledger_tool(payment):
    client = ScriptedClient([scripted_call(LEDGER_TOOL, operation_id="x"), done()])
    result = run_scenario(payment, "llm", llm_client=client)
    errors = [e for e in result.events if e.event_type == EventType.TOOL_ERROR]
    assert errors[0].details["kind"] == "unknown_tool"


def test_invalid_json_arguments_are_reported_to_the_model(payment):
    bad = scripted_call("validate_order")
    bad.tool_calls[0].arguments = "{not json"
    client = ScriptedClient([bad, done()])
    result = run_scenario(payment, "llm", llm_client=client)
    assert any(e.details.get("kind") == "invalid_arguments" for e in result.events)
    assert "not a valid JSON object" in client.calls[1][-1]["content"]


def test_turn_budget_stops_a_looping_model(payment):
    looping = [scripted_call("validate_order", order_id="order-1") for _ in range(100)]
    result = run_scenario(payment, "llm", llm_client=ScriptedClient(looping))
    assert not result.success
    assert result.error in {"max_llm_turns_exceeded", "max_tool_calls_exceeded"}


def test_agent_decisions_are_recorded_in_the_trace(payment):
    client = ScriptedClient([scripted_call("validate_order", order_id="order-1"), done()])
    result = run_scenario(payment, "llm", llm_client=client)
    decisions = [e for e in result.events if e.event_type == EventType.AGENT_DECISION]
    assert len(decisions) == 2
    assert decisions[0].details["tool_calls"][0]["name"] == "validate_order"
    assert decisions[1].details["content"] == "All steps completed."
