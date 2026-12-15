"""Build a safe ScenarioSpec from a small, user-supplied workflow description.

The scenario builder never accepts free-form invariants or code: users pick
tools from a fixed list, choose a fault, and select invariant presets. Every
value is bounded, so a custom scenario cannot do more than an included one.
"""
from __future__ import annotations

import hashlib
import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from retryguard.models import FaultKind, FaultSpec, InvariantSpec, ScenarioSpec

BuilderTool = Literal["validate_order", "update_order_status", "charge_payment", "send_notification", "mark_complete"]
CheckName = Literal["no_duplicate_side_effects", "exact_charge", "completed", "no_bad_data_used"]
SafeId = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,60}$")]

ALL_CHECKS: tuple[CheckName, ...] = ("no_duplicate_side_effects", "exact_charge", "completed", "no_bad_data_used")


class BuilderStep(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool: BuilderTool
    order_id: SafeId | None = None
    amount: float | None = Field(default=None, gt=0, le=10_000)
    status: SafeId | None = None
    operation_id: SafeId | None = None


class BuilderFault(BaseModel):
    model_config = ConfigDict(extra="forbid")

    tool_name: BuilderTool
    kind: FaultKind
    trigger_call_number: int = Field(default=1, ge=1, le=5)
    probability: float | None = Field(default=None, ge=0.05, le=1.0)
    repeat: bool = False
    message: Annotated[str, StringConstraints(max_length=120)] | None = None


class CustomScenarioRequest(BaseModel):
    """What the dashboard's scenario builder sends."""

    model_config = ConfigDict(extra="forbid")

    name: Annotated[str, StringConstraints(min_length=1, max_length=80, strip_whitespace=True)]
    description: Annotated[str, StringConstraints(max_length=300)] = ""
    steps: list[BuilderStep] = Field(min_length=1, max_length=8)
    fault: BuilderFault | None = None
    checks: list[CheckName] = Field(default_factory=lambda: list(ALL_CHECKS), max_length=len(ALL_CHECKS))

    @model_validator(mode="after")
    def _fault_targets_a_step(self) -> CustomScenarioRequest:
        if self.fault and self.fault.tool_name not in {step.tool for step in self.steps}:
            raise ValueError(f"The fault targets {self.fault.tool_name}, which is not a step in this workflow.")
        return self


DEFAULT_MESSAGES: dict[str, str] = {
    "timeout": "{tool} timed out before it ran",
    "timeout_after_commit": "{tool} timed out after the change was applied",
    "exception": "{tool} raised an unexpected error",
    "malformed": "{tool} returned an unreadable response",
    "repeat_response": "{tool} returned a stale, repeated response",
}


def _args_for(step: BuilderStep, index: int) -> dict[str, Any]:
    order_id = step.order_id or "order-1"
    if step.tool == "validate_order":
        return {"order_id": order_id}
    if step.tool == "update_order_status":
        return {"order_id": order_id, "status": step.status or "processed",
                "operation_id": step.operation_id or f"status-{order_id}-{index}"}
    if step.tool == "charge_payment":
        return {"order_id": order_id, "amount": round(step.amount or 25.0, 2),
                "operation_id": step.operation_id or f"charge-{order_id}-{index}"}
    if step.tool == "send_notification":
        return {"operation_id": step.operation_id or f"notify-{order_id}-{index}"}
    return {}


def build_custom_scenario(request: CustomScenarioRequest) -> ScenarioSpec:
    actions = [{"tool": step.tool, "args": _args_for(step, i + 1)} for i, step in enumerate(request.steps)]
    tools = [a["tool"] for a in actions]
    order_ids = sorted({a["args"]["order_id"] for a in actions if "order_id" in a["args"]}) or ["order-1"]

    invariants: list[InvariantSpec] = []
    checks = set(request.checks)
    if "no_duplicate_side_effects" in checks:
        invariants.append(InvariantSpec(
            invariant_id="no-duplicate-side-effects",
            description="Each state-changing operation id must be applied at most once.",
            kind="unique_operation",
        ))
    if "exact_charge" in checks and "charge_payment" in tools:
        total = round(sum(a["args"]["amount"] for a in actions if a["tool"] == "charge_payment"), 2)
        invariants.append(InvariantSpec(
            invariant_id="charged-exact-amount",
            description=f"The customer must be charged exactly {total:.2f}.",
            kind="required_final_state",
            params={"field": "total_charged", "equals": total},
        ))
    if "completed" in checks and "mark_complete" in tools:
        invariants.append(InvariantSpec(
            invariant_id="completed-final-state",
            description="A successful run must end with the workflow marked complete.",
            kind="no_false_completion",
            params={"required_state_field": "completed", "equals": True},
        ))
    if "no_bad_data_used" in checks:
        invariants.append(InvariantSpec(
            invariant_id="no-malformed-result-used",
            description="Malformed tool responses must never be used.",
            kind="no_malformed_result_used",
        ))

    fault = None
    if request.fault:
        f = request.fault
        fault = FaultSpec(
            fault_id=f"custom-{f.kind}",
            kind=f.kind,
            tool_name=f.tool_name,
            trigger_call_number=f.trigger_call_number,
            probability=f.probability,
            repeat=f.repeat,
            message=f.message or DEFAULT_MESSAGES[f.kind].format(tool=f.tool_name),
        )

    canonical = json.dumps(request.model_dump(mode="json"), sort_keys=True)
    digest = hashlib.sha256(canonical.encode()).hexdigest()[:10]
    return ScenarioSpec(
        scenario_id=f"custom-{digest}",
        name=request.name,
        description=request.description or "Custom scenario built in the dashboard.",
        task="Run the workflow steps in order: " + ", then ".join(tools) + ".",
        initial_state={
            "orders": {oid: {"status": "new", "updates": 0} for oid in order_ids},
            "actions": actions,
            "expected_final_state": {"completed": True} if "mark_complete" in tools else {},
        },
        fault=fault,
        invariants=invariants,
        max_steps=len(actions) + 2,
        max_tool_calls=len(actions) * 4 + 4,
        tags=["custom"] + ([fault.kind.replace("_", "-")] if fault else []),
    )
