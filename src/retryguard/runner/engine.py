from __future__ import annotations

import copy
import time
from typing import Any
from uuid import uuid4

from retryguard.faults.injector import FaultInjector, InjectedFault
from retryguard.invariants.checker import check_invariants
from retryguard.models import EventType, RunResult, ScenarioSpec
from retryguard.recorder.recorder import EventRecorder
from retryguard.recovery.policies import RecoveryPolicy, get_policy

# Tools whose effects are visible outside the agent. Retrying them blindly can
# duplicate the effect, so each call carries an operation id (idempotency key).
STATE_CHANGING_TOOLS = {"update_order_status", "send_notification", "charge_payment", "mark_complete"}
SUPPORTED_TOOLS = STATE_CHANGING_TOOLS | {"validate_order", "read_file", "transform_data"}


class ToolExecutionError(RuntimeError):
    def __init__(self, message: str, reason: str = "tool_execution_error"):
        super().__init__(message)
        self.reason = reason


def operation_id_for(tool_name: str, args: dict[str, Any]) -> str:
    """Stable idempotency key for a state-changing call."""
    if args.get("operation_id"):
        return str(args["operation_id"])
    return f"{tool_name}:{args.get('order_id', 'default')}"


def _execute_tool(
    tool_name: str,
    args: dict[str, Any],
    state: dict[str, Any],
    fault_injector: FaultInjector,
) -> dict[str, Any]:
    fault_injector.before_call(tool_name)

    if tool_name == "validate_order":
        order_id = args.get("order_id", "order-1")
        state.setdefault("validated_orders", [])
        if order_id not in state["validated_orders"]:
            state["validated_orders"].append(order_id)
        result = {"order_id": order_id, "valid": True}
    elif tool_name == "update_order_status":
        order_id = args.get("order_id", "order-1")
        status = args.get("status", "processed")
        state.setdefault("orders", {})
        state["orders"].setdefault(order_id, {"status": "new", "updates": 0})
        state["orders"][order_id]["status"] = status
        state["orders"][order_id]["updates"] += 1
        result = {"order_id": order_id, "status": status, "updates": state["orders"][order_id]["updates"]}
    elif tool_name == "send_notification":
        operation_id = args.get("operation_id", "notification-1")
        state.setdefault("notifications", [])
        state["notifications"].append(operation_id)
        result = {"operation_id": operation_id, "sent": True}
    elif tool_name == "charge_payment":
        amount = float(args.get("amount", 0))
        state.setdefault("payments", [])
        state["payments"].append({"operation_id": operation_id_for(tool_name, args), "amount": amount})
        state["total_charged"] = round(state.get("total_charged", 0) + amount, 2)
        result = {"charged": amount, "total_charged": state["total_charged"]}
    elif tool_name == "read_file":
        path = args.get("path", "input.txt")
        result = {"path": path, "content": state.get("files", {}).get(path, "sample content")}
    elif tool_name == "transform_data":
        payload = args.get("payload", {})
        result = {"transformed": True, "payload": payload}
    elif tool_name == "mark_complete":
        state["completed"] = True
        result = {"completed": True}
    else:
        raise ToolExecutionError(f"Unknown tool: {tool_name}", reason="unknown_tool")

    if tool_name in STATE_CHANGING_TOOLS:
        # The downstream system keeps a ledger of applied operation ids. A
        # state-aware agent can query it before retrying (like an idempotency store).
        state.setdefault("operation_history", []).append(operation_id_for(tool_name, args))

    return fault_injector.after_call(tool_name, result)


def _validate_result(tool_name: str, result: Any) -> None:
    if isinstance(result, dict) and result.get("_malformed"):
        raise ToolExecutionError(f"Malformed response from {tool_name}", reason="malformed")
    if isinstance(result, dict) and result.get("_repeated_response"):
        raise ToolExecutionError(f"Stale repeated response from {tool_name}", reason="repeated_response")


def execute_and_record(
    recorder: EventRecorder,
    state: dict[str, Any],
    injector: FaultInjector,
    *,
    step: int,
    tool_name: str,
    args: dict[str, Any],
    attempt: int,
) -> tuple[Any, Exception | None]:
    """Run one tool call and record FAULT_INJECTED / STATE_CHANGED / TOOL_RESULT events.

    Returns ``(result, None)`` on an accepted result, or ``(rejected_or_none, failure)``.
    Shared by the simulated policies and the LLM agent so both produce identical traces.
    """
    is_state_changing = tool_name in STATE_CHANGING_TOOLS
    before_state = copy.deepcopy(state)
    result: Any = None
    failure: Exception | None = None
    try:
        result = _execute_tool(tool_name, args, state, injector)
    except (InjectedFault, ToolExecutionError) as exc:
        failure = exc

    if injector.active:
        spec = injector.spec
        recorder.emit(EventType.FAULT_INJECTED, step=step, name=tool_name, details={
            "kind": spec.kind if spec else "unknown",
            "message": spec.message if spec else "",
            "attempt": attempt,
        })

    # Record side effects even when the call itself failed: a commit followed
    # by a timeout is exactly the case recovery must handle.
    if is_state_changing and state != before_state:
        recorder.emit(EventType.STATE_CHANGED, step=step, name=tool_name, details={
            "operation_id": operation_id_for(tool_name, args),
            "attempt": attempt,
            "state_snapshot": copy.deepcopy(state),
        })

    if failure is None:
        try:
            _validate_result(tool_name, result)
        except ToolExecutionError as exc:
            # Keep rejected payloads in the trace for auditing, but never use them.
            recorder.emit(EventType.TOOL_RESULT, step=step, name=tool_name, details={
                "result": result,
                "malformed": exc.reason == "malformed",
                "rejected_reason": exc.reason,
                "malformed_used": False,
                "accepted": False,
                "attempt": attempt,
            })
            return result, exc
        recorder.emit(EventType.TOOL_RESULT, step=step, name=tool_name, details={
            "result": result, "malformed_used": False, "attempt": attempt,
        })
    return result, failure


def failure_kind(failure: Exception) -> str:
    return getattr(failure, "kind", None) or getattr(failure, "reason", "tool_execution_error")


class _Run:
    """Mutable state for one scenario execution."""

    def __init__(self, scenario: ScenarioSpec, policy_name: str, policy: RecoveryPolicy, seed: int):
        self.scenario = scenario
        self.policy_name = policy_name
        self.policy = policy
        self.recorder = EventRecorder(str(uuid4()))
        self.injector = FaultInjector(scenario.fault, seed=seed)
        self.state = copy.deepcopy(scenario.initial_state)
        self.actions: list[dict[str, Any]] = self.state.pop("actions", [])
        # Expected results are part of the scenario contract, not runtime state.
        self.state.pop("expected_final_state", None)
        self.state.setdefault("operation_history", [])
        self.tool_calls = 0
        self.retries = 0

    def emit(self, event_type: EventType, **kwargs: Any) -> None:
        self.recorder.emit(event_type, **kwargs)

    def run_action(self, step: int, tool_name: str, args: dict[str, Any]) -> str | None:
        """Execute one action with the policy's retries. Returns an error string or None."""
        is_state_changing = tool_name in STATE_CHANGING_TOOLS
        op_id = operation_id_for(tool_name, args) if is_state_changing else None

        for attempt in range(1, self.policy.max_retries + 2):
            if self.tool_calls >= self.scenario.max_tool_calls:
                return "max_tool_calls_exceeded"
            self.tool_calls += 1
            self.emit(EventType.TOOL_CALL, step=step, name=tool_name, details={"args": args, "attempt": attempt})

            _result, failure = execute_and_record(
                self.recorder, self.state, self.injector, step=step, tool_name=tool_name, args=args, attempt=attempt
            )
            if failure is None:
                return None

            kind = failure_kind(failure)
            self.emit(EventType.TOOL_ERROR, step=step, name=tool_name, details={
                "error": str(failure), "kind": kind, "attempt": attempt,
            })

            if attempt > self.policy.max_retries:
                return f"{kind}: {failure}" if isinstance(failure, InjectedFault) else str(failure)

            self.retries += 1
            already_applied = bool(op_id) and op_id in self.state.get("operation_history", [])
            self.emit(EventType.RECOVERY, step=step, name=self.policy_name, details={
                "action": "resume_from_state" if self.policy.state_aware and already_applied else "retry",
                "attempt": attempt + 1,
                "state_aware": self.policy.state_aware,
                "operation_already_applied": already_applied if self.policy.state_aware else None,
            })
            if self.policy.state_aware and already_applied:
                # The effect is already visible downstream: do not replay it.
                self.emit(EventType.TOOL_RESULT, step=step, name=tool_name, details={
                    "result": {"operation_id": op_id, "resumed": True},
                    "resumed_from_state": True,
                    "attempt": attempt + 1,
                })
                return None
        return None  # pragma: no cover - loop always returns


def finalize_run(
    *,
    scenario: ScenarioSpec,
    recorder: EventRecorder,
    state: dict[str, Any],
    injector: FaultInjector,
    policy_name: str,
    seed: int,
    error: str | None,
    finished: bool,
    tool_calls: int,
    retries: int,
    started_at: float,
    step: int = 0,
    extra: dict[str, Any] | None = None,
) -> RunResult:
    """Shared end-of-run logic for the simulator and the LLM agent.

    Success contract: the agent finished without an error and the scenario's
    expected final state holds. Invariants are then checked against the trace.
    """
    required = scenario.initial_state.get("expected_final_state", {})
    final_state = copy.deepcopy(state)
    success = error is None and finished and all(
        final_state.get(key) == value for key, value in required.items()
    )
    recorder.emit(EventType.RUN_FINISHED, step=step, details={
        "success": success, "error": error, "final_state": final_state,
    })
    violations = check_invariants(scenario.invariants, recorder.events, final_state)
    for violation in violations:
        recorder.emit(EventType.INVARIANT_VIOLATION, step=step, name=violation["invariant_id"], details=violation)
    first_sequence = min(
        (v.get("sequence") for v in violations if isinstance(v.get("sequence"), int)),
        default=None,
    )
    return RunResult(
        run_id=recorder.run_id,
        scenario_id=scenario.scenario_id,
        policy=policy_name,
        seed=seed,
        success=success,
        final_state=final_state,
        event_count=len(recorder.events),
        tool_calls=tool_calls,
        retries=retries,
        invariant_violations=violations,
        first_violation_sequence=first_sequence,
        fault_injected=injector.injected,
        fault_injections=injector.injection_count,
        error=error,
        duration_ms=(time.perf_counter() - started_at) * 1000,
        events=recorder.events,
        **(extra or {}),
    )


def run_scenario(
    scenario: ScenarioSpec,
    policy_name: str = "none",
    *,
    seed: int = 7,
    llm_client: Any = None,
) -> RunResult:
    """Run a scenario with a recovery policy.

    Simulated policies (``none``, ``retry``, ``state_aware``) follow a fixed
    recovery rule. LLM policies (``llm``, ``llm_state_aware``) hand the workflow
    to a real language model that decides for itself how to recover; the same
    fault injector and invariant checker judge the outcome.

    Faults are deterministic unless the scenario's fault sets ``probability``; in
    that case ``seed`` controls which calls fail.
    """
    policy = get_policy(policy_name)
    if policy.agent == "llm":
        from retryguard.agents.llm_agent import run_llm_scenario

        return run_llm_scenario(scenario, policy, seed=seed, client=llm_client)

    run = _Run(scenario, policy_name, policy, seed)
    start = time.perf_counter()
    error: str | None = None
    step = 0

    run.emit(EventType.RUN_STARTED, details={
        "scenario_id": scenario.scenario_id, "policy": policy_name, "seed": seed, "agent": "simulated",
    })

    for action_index, action in enumerate(run.actions):
        if step >= scenario.max_steps:
            error = "max_steps_exceeded"
            break
        step += 1
        tool_name = action.get("tool", "")
        args = copy.deepcopy(action.get("args", {}))
        run.emit(EventType.STEP_STARTED, step=step, name=tool_name, details={"action_index": action_index})
        error = run.run_action(step, tool_name, args)
        if error:
            break

    return finalize_run(
        scenario=scenario,
        recorder=run.recorder,
        state=run.state,
        injector=run.injector,
        policy_name=policy_name,
        seed=seed,
        error=error,
        finished=step == len(run.actions),
        tool_calls=run.tool_calls,
        retries=run.retries,
        started_at=start,
        step=step,
    )
