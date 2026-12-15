from pathlib import Path

import pytest

from retryguard.models import EventType
from retryguard.runner.engine import run_scenario
from retryguard.scenarios import load_scenarios

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(scope="module")
def scenarios():
    return load_scenarios(ROOT / "scenarios")


def test_blind_retry_double_charges_after_commit_timeout(scenarios):
    result = run_scenario(scenarios["payment_timeout_after_commit"], "retry")
    assert result.success  # the workflow "looks" fine...
    assert result.final_state["total_charged"] == pytest.approx(99.98)  # ...but charged twice
    ids = {v["invariant_id"] for v in result.invariant_violations}
    assert {"single-charge", "charged-exact-amount"} <= ids


def test_state_aware_charges_exactly_once(scenarios):
    result = run_scenario(scenarios["payment_timeout_after_commit"], "state_aware")
    assert result.success
    assert result.final_state["total_charged"] == pytest.approx(49.99)
    assert not result.invariant_violations
    recovery = [e for e in result.events if e.event_type == EventType.RECOVERY]
    assert recovery[0].details["action"] == "resume_from_state"


def test_commit_before_timeout_is_recorded_as_state_change(scenarios):
    result = run_scenario(scenarios["payment_timeout_after_commit"], "none")
    assert not result.success
    changes = [e for e in result.events if e.event_type == EventType.STATE_CHANGED]
    assert changes and changes[0].details["operation_id"] == "charge-order-1"


def test_stale_repeated_response_is_rejected_not_silently_accepted(scenarios):
    none = run_scenario(scenarios["order_stale_response"], "none")
    assert not none.success
    assert "Stale repeated response" in (none.error or "")
    rejected = [
        e for e in none.events
        if e.event_type == EventType.TOOL_RESULT and e.details.get("rejected_reason") == "repeated_response"
    ]
    assert len(rejected) == 1


def test_stale_response_retry_duplicates_but_state_aware_does_not(scenarios):
    retry = run_scenario(scenarios["order_stale_response"], "retry")
    state_aware = run_scenario(scenarios["order_stale_response"], "state_aware")
    assert retry.final_state["orders"]["order-7"]["updates"] == 2
    assert state_aware.final_state["orders"]["order-7"]["updates"] == 1
    assert retry.invariant_violations and not state_aware.invariant_violations


def test_seed_changes_outcomes_for_probabilistic_scenario(scenarios):
    scenario = scenarios["flaky_notification"]
    outcomes = {run_scenario(scenario, "retry", seed=seed).success for seed in range(30)}
    assert outcomes == {True, False}
    first = run_scenario(scenario, "retry", seed=3)
    again = run_scenario(scenario, "retry", seed=3)
    assert (first.success, first.tool_calls) == (again.success, again.tool_calls)


def test_violations_are_also_recorded_as_trace_events(scenarios):
    result = run_scenario(scenarios["order_malformed_response"], "retry")
    events = [e for e in result.events if e.event_type == EventType.INVARIANT_VIOLATION]
    assert [e.name for e in events] == [v["invariant_id"] for v in result.invariant_violations]


def test_every_shipped_scenario_shows_its_fault(scenarios):
    for scenario in scenarios.values():
        result = run_scenario(scenario, "none", seed=1)
        if scenario.fault and scenario.fault.probability is None:
            assert result.fault_injected, scenario.scenario_id
            assert any(e.event_type == EventType.FAULT_INJECTED for e in result.events)
