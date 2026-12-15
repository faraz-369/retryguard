import pytest
from pydantic import ValidationError

from retryguard.runner.engine import run_scenario
from retryguard.scenarios.builder import CustomScenarioRequest, build_custom_scenario

PAYMENT = {
    "name": "Two-item checkout",
    "steps": [
        {"tool": "validate_order", "order_id": "order-9"},
        {"tool": "charge_payment", "order_id": "order-9", "amount": 20},
        {"tool": "charge_payment", "order_id": "order-9", "amount": 5.5},
        {"tool": "mark_complete"},
    ],
    "fault": {"tool_name": "charge_payment", "kind": "timeout_after_commit", "trigger_call_number": 2},
}


def test_builder_produces_a_runnable_scenario_with_presets():
    spec = build_custom_scenario(CustomScenarioRequest.model_validate(PAYMENT))
    assert spec.scenario_id.startswith("custom-")
    kinds = {inv.kind: inv for inv in spec.invariants}
    assert kinds["required_final_state"].params == {"field": "total_charged", "equals": 25.5}
    assert set(kinds) == {"unique_operation", "required_final_state", "no_false_completion",
                          "no_malformed_result_used"}
    assert spec.initial_state["orders"] == {"order-9": {"status": "new", "updates": 0}}
    ops = [a["args"].get("operation_id") for a in spec.initial_state["actions"]]
    assert ops[1] != ops[2]  # each step gets its own idempotency key

    blind = run_scenario(spec, "retry")
    safe = run_scenario(spec, "state_aware")
    assert {v["invariant_id"] for v in blind.invariant_violations} == {
        "no-duplicate-side-effects", "charged-exact-amount"}
    assert safe.success and not safe.invariant_violations


def test_builder_ids_are_deterministic():
    a = build_custom_scenario(CustomScenarioRequest.model_validate(PAYMENT))
    b = build_custom_scenario(CustomScenarioRequest.model_validate(PAYMENT))
    assert a.scenario_id == b.scenario_id


def test_inapplicable_presets_are_skipped():
    spec = build_custom_scenario(CustomScenarioRequest.model_validate(
        {"name": "Notify", "steps": [{"tool": "send_notification"}], "checks": ["exact_charge", "completed"]}))
    assert spec.invariants == [] and spec.fault is None


@pytest.mark.parametrize("bad", [
    {"name": "x", "steps": []},
    {"name": "x", "steps": [{"tool": "rm_rf"}]},
    {"name": "x", "steps": [{"tool": "validate_order", "order_id": "../../etc"}]},
    {"name": "x", "steps": [{"tool": "charge_payment", "amount": -1}]},
    {"name": "x", "steps": [{"tool": "mark_complete"}] * 9},
    {"name": "x", "steps": [{"tool": "mark_complete"}], "fault": {"tool_name": "charge_payment", "kind": "timeout"}},
    {"name": "x", "steps": [{"tool": "mark_complete", "code": "import os"}]},
])
def test_builder_rejects_unsafe_or_invalid_input(bad):
    with pytest.raises(ValidationError):
        CustomScenarioRequest.model_validate(bad)
