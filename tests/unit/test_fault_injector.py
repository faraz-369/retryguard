from retryguard.faults.injector import FaultInjector, InjectedFault
from retryguard.models import FaultSpec


def test_timeout_injects_on_configured_call():
    injector = FaultInjector(FaultSpec(
        fault_id="f1", kind="timeout", tool_name="send_notification",
        trigger_call_number=2, message="timeout"
    ))
    injector.before_call("send_notification")
    try:
        injector.before_call("send_notification")
    except InjectedFault as exc:
        assert exc.kind == "timeout"
    else:
        raise AssertionError("Expected fault on second call")


def test_unrelated_tool_does_not_trigger_fault():
    injector = FaultInjector(FaultSpec(
        fault_id="f1", kind="exception", tool_name="send_notification"
    ))
    injector.before_call("read_file")
    assert not injector.injected


def _spec(**kwargs):
    base = {"fault_id": "f", "kind": "malformed", "tool_name": "transform_data"}
    base.update(kwargs)
    return FaultSpec(**base)


def test_malformed_with_repeat_fails_every_call():
    injector = FaultInjector(_spec(repeat=True))
    for _ in range(3):
        injector.before_call("transform_data")
        assert injector.after_call("transform_data", {"ok": True})["_malformed"] is True
    assert injector.injection_count == 3


def test_malformed_without_repeat_fails_only_once():
    injector = FaultInjector(_spec())
    injector.before_call("transform_data")
    assert injector.after_call("transform_data", {"ok": True}).get("_malformed")
    injector.before_call("transform_data")
    assert injector.after_call("transform_data", {"ok": True}) == {"ok": True}


def test_timeout_after_commit_raises_after_the_tool_runs():
    injector = FaultInjector(_spec(kind="timeout_after_commit", tool_name="charge_payment"))
    injector.before_call("charge_payment")  # must not raise before execution
    try:
        injector.after_call("charge_payment", {"charged": 10})
    except InjectedFault as exc:
        assert exc.kind == "timeout_after_commit"
    else:
        raise AssertionError("Expected timeout after commit")


def test_probabilistic_faults_depend_on_seed_and_are_reproducible():
    def pattern(seed):
        injector = FaultInjector(_spec(kind="exception", repeat=True, probability=0.5), seed=seed)
        hits = []
        for _ in range(20):
            try:
                injector.before_call("transform_data")
                hits.append(False)
            except InjectedFault:
                hits.append(True)
        return hits

    assert pattern(1) == pattern(1)
    assert pattern(1) != pattern(2)


def test_unknown_fault_kind_is_rejected_by_schema():
    import pytest
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        _spec(kind="explode")
