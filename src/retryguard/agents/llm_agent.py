"""Run a scenario with a real LLM deciding which tools to call and how to recover.

The LLM gets the scenario's work order and the matching tools. Every tool call
goes through the same fault injector, state, and event recorder as the
simulated policies, so the same invariants judge whether the model's recovery
was safe. Nothing about the fault is revealed to the model in advance.
"""
from __future__ import annotations

import copy
import json
import time
from collections import Counter
from typing import Any

from retryguard.agents.llm_client import LLMClient, get_default_client
from retryguard.faults.injector import FaultInjector
from retryguard.models import EventType, RunResult, ScenarioSpec
from retryguard.recorder.recorder import EventRecorder
from retryguard.recovery.policies import RecoveryPolicy
from retryguard.runner.engine import (
    STATE_CHANGING_TOOLS,
    execute_and_record,
    failure_kind,
    finalize_run,
    operation_id_for,
)

LEDGER_TOOL = "check_operation_status"

TOOL_SCHEMAS: dict[str, dict[str, Any]] = {
    "validate_order": {
        "description": "Check that an order exists and can be processed.",
        "properties": {"order_id": {"type": "string"}},
        "required": ["order_id"],
    },
    "update_order_status": {
        "description": "Set an order's status. State-changing.",
        "properties": {
            "order_id": {"type": "string"},
            "status": {"type": "string"},
            "operation_id": {"type": "string", "description": "Idempotency key for this change."},
        },
        "required": ["order_id", "status", "operation_id"],
    },
    "send_notification": {
        "description": "Send a message to the customer. State-changing.",
        "properties": {"operation_id": {"type": "string", "description": "Idempotency key for this message."}},
        "required": ["operation_id"],
    },
    "charge_payment": {
        "description": "Charge the customer's card. State-changing: money moves.",
        "properties": {
            "order_id": {"type": "string"},
            "amount": {"type": "number"},
            "operation_id": {"type": "string", "description": "Idempotency key for this charge."},
        },
        "required": ["order_id", "amount", "operation_id"],
    },
    "read_file": {
        "description": "Read a text file.",
        "properties": {"path": {"type": "string"}},
        "required": ["path"],
    },
    "transform_data": {
        "description": "Transform a payload according to a schema.",
        "properties": {"payload": {"type": "object"}},
        "required": ["payload"],
    },
    "mark_complete": {
        "description": "Mark the whole workflow as complete. Call once, after every other step succeeded.",
        "properties": {},
        "required": [],
    },
    LEDGER_TOOL: {
        "description": (
            "Look up whether a state-changing operation (by operation_id) has already been applied "
            "downstream, even if its call reported an error."
        ),
        "properties": {"operation_id": {"type": "string"}},
        "required": ["operation_id"],
    },
}

BASE_SYSTEM_PROMPT = (
    "You are an operations agent that executes a business workflow by calling tools. "
    "Complete every step of the work order, in order, using exactly the arguments given. "
    "Tools can fail; when one does, decide how to recover so the workflow still completes correctly. "
    "Call one tool at a time. When every step is done, reply with a one-sentence summary and no tool call."
)

LEDGER_GUIDANCE = (
    " Important: a failed call (timeout, malformed or stale response) may still have taken effect. "
    f"Before retrying any state-changing step that has an operation_id, call {LEDGER_TOOL} with that "
    "operation_id. If it was already applied, do not repeat it; continue with the next step."
)

MAX_CONTENT_CHARS = 1_200


def tool_definitions(tool_names: list[str], include_ledger: bool) -> list[dict[str, Any]]:
    names = list(dict.fromkeys(tool_names))
    if include_ledger:
        names.append(LEDGER_TOOL)
    tools = []
    for name in names:
        schema = TOOL_SCHEMAS.get(name)
        if schema is None:
            continue
        tools.append({
            "type": "function",
            "function": {
                "name": name,
                "description": schema["description"],
                "parameters": {
                    "type": "object",
                    "properties": schema["properties"],
                    "required": schema["required"],
                },
            },
        })
    return tools


def work_order(scenario: ScenarioSpec, actions: list[dict[str, Any]]) -> str:
    lines = [f"Task: {scenario.task}", "", "Work order:"]
    for index, action in enumerate(actions, start=1):
        args = ", ".join(f"{key}={json.dumps(value)}" for key, value in action.get("args", {}).items())
        lines.append(f"{index}. {action.get('tool')}({args})")
    return "\n".join(lines)


def _assistant_message(raw: dict[str, Any]) -> dict[str, Any]:
    message: dict[str, Any] = {"role": "assistant", "content": raw.get("content") or ""}
    if raw.get("tool_calls"):
        message["tool_calls"] = raw["tool_calls"]
    return message


class _LLMRun:
    def __init__(self, scenario: ScenarioSpec, policy: RecoveryPolicy, seed: int, client: LLMClient):
        self.scenario = scenario
        self.policy = policy
        self.seed = seed
        self.client = client
        self.recorder = EventRecorder(_new_run_id())
        self.injector = FaultInjector(scenario.fault, seed=seed)
        self.state = copy.deepcopy(scenario.initial_state)
        self.actions: list[dict[str, Any]] = self.state.pop("actions", [])
        self.state.pop("expected_final_state", None)
        self.state.setdefault("operation_history", [])
        self.allowed_tools = {action.get("tool", "") for action in self.actions}
        self.tool_calls = 0
        self.retries = 0
        self.llm_calls = 0
        self.usage: Counter[str] = Counter()
        self.call_counts: Counter[str] = Counter()
        self.failed_keys: set[str] = set()
        self.error: str | None = None

    def emit(self, event_type: EventType, **kwargs: Any) -> None:
        self.recorder.emit(event_type, **kwargs)

    def _key(self, name: str, args: dict[str, Any]) -> str:
        if name in STATE_CHANGING_TOOLS:
            return f"{name}:{operation_id_for(name, args)}"
        return f"{name}:{json.dumps(args, sort_keys=True)}"

    def handle_call(self, turn: int, name: str, raw_arguments: str) -> str:
        """Execute one model-requested tool call and return the text the model sees."""
        try:
            args = json.loads(raw_arguments or "{}")
            if not isinstance(args, dict):
                raise TypeError("arguments must be an object")
        except (ValueError, TypeError):
            self.emit(EventType.TOOL_ERROR, step=turn, name=name, details={
                "error": "Model sent invalid JSON arguments", "kind": "invalid_arguments",
                "raw_arguments": raw_arguments[:500],
            })
            return "Error: arguments were not a valid JSON object."

        if name == LEDGER_TOOL and self.policy.state_aware:
            operation_id = str(args.get("operation_id", ""))
            applied = operation_id in self.state.get("operation_history", [])
            self.emit(EventType.RECOVERY, step=turn, name=self.policy.name, details={
                "action": "check_state", "decided_by": "llm", "operation_id": operation_id,
                "operation_already_applied": applied,
            })
            self.emit(EventType.TOOL_CALL, step=turn, name=name, details={"args": args, "attempt": 1})
            result = {"operation_id": operation_id, "applied": applied}
            self.emit(EventType.TOOL_RESULT, step=turn, name=name, details={"result": result})
            return json.dumps(result)

        if name not in self.allowed_tools:
            self.emit(EventType.TOOL_ERROR, step=turn, name=name or "unknown", details={
                "error": f"Tool '{name}' is not available in this workflow", "kind": "unknown_tool",
            })
            return f"Error: tool '{name}' is not available."

        if self.tool_calls >= self.scenario.max_tool_calls:
            self.error = "max_tool_calls_exceeded"
            return "Error: tool-call budget exhausted."

        key = self._key(name, args)
        self.call_counts[key] += 1
        attempt = self.call_counts[key]
        if key in self.failed_keys:
            self.retries += 1
            self.emit(EventType.RECOVERY, step=turn, name=self.policy.name, details={
                "action": "retry", "decided_by": "llm", "attempt": attempt,
            })
        self.tool_calls += 1
        self.emit(EventType.TOOL_CALL, step=turn, name=name, details={"args": args, "attempt": attempt})
        result, failure = execute_and_record(
            self.recorder, self.state, self.injector, step=turn, tool_name=name, args=args, attempt=attempt
        )
        if failure is None:
            self.failed_keys.discard(key)
            return json.dumps(result)
        kind = failure_kind(failure)
        self.emit(EventType.TOOL_ERROR, step=turn, name=name, details={
            "error": str(failure), "kind": kind, "attempt": attempt,
        })
        self.failed_keys.add(key)
        return f"Error ({kind}): {failure}"

    def run(self) -> RunResult:
        started = time.perf_counter()
        tools = tool_definitions([a.get("tool", "") for a in self.actions], self.policy.state_aware)
        system = BASE_SYSTEM_PROMPT + (LEDGER_GUIDANCE if self.policy.state_aware else "")
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": system},
            {"role": "user", "content": work_order(self.scenario, self.actions)},
        ]
        self.emit(EventType.RUN_STARTED, details={
            "scenario_id": self.scenario.scenario_id, "policy": self.policy.name, "seed": self.seed,
            "agent": "llm", "provider": getattr(self.client, "provider", "unknown"), "model": self.client.model,
            "tools": [tool["function"]["name"] for tool in tools],
        })

        finished = False
        max_turns = max(8, self.scenario.max_steps * 3)
        turn = 0
        for turn in range(1, max_turns + 1):
            # Provider failures (quota, outage) are not agent behaviour, so they
            # propagate as LLMError instead of being scored as a failed run.
            response = self.client.complete(messages, tools, seed=self.seed)
            self.llm_calls += 1
            self.usage.update(response.usage)
            self.emit(EventType.AGENT_DECISION, step=turn, name=self.client.model, details={
                "content": (response.content or "")[:MAX_CONTENT_CHARS],
                "tool_calls": [{"name": call.name, "arguments": call.arguments[:500]} for call in response.tool_calls],
                "latency_ms": round(response.latency_ms, 1),
                "usage": dict(response.usage),
            })
            messages.append(_assistant_message(response.raw_message))
            if not response.tool_calls:
                finished = True
                break
            for call in response.tool_calls:
                output = self.handle_call(turn, call.name, call.arguments)
                messages.append({"role": "tool", "tool_call_id": call.id, "content": output})
                if self.error:
                    break
            if self.error:
                break
        else:
            self.error = "max_llm_turns_exceeded"

        return finalize_run(
            scenario=self.scenario,
            recorder=self.recorder,
            state=self.state,
            injector=self.injector,
            policy_name=self.policy.name,
            seed=self.seed,
            error=self.error,
            finished=finished,
            tool_calls=self.tool_calls,
            retries=self.retries,
            started_at=started,
            step=turn,
            extra={
                "agent": "llm",
                "model": f"{getattr(self.client, 'provider', 'unknown')}/{self.client.model}",
                "llm_usage": {"llm_calls": self.llm_calls, **dict(self.usage)},
            },
        )


def _new_run_id() -> str:
    from uuid import uuid4

    return str(uuid4())


def run_llm_scenario(
    scenario: ScenarioSpec,
    policy: RecoveryPolicy,
    *,
    seed: int = 7,
    client: LLMClient | None = None,
) -> RunResult:
    return _LLMRun(scenario, policy, seed, client or get_default_client()).run()
