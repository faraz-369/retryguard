from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


@dataclass(frozen=True)
class RecoveryPolicy:
    name: str
    max_retries: int
    state_aware: bool = False
    agent: Literal["simulated", "llm"] = "simulated"
    label: str = ""
    description: str = ""


POLICIES = {
    "none": RecoveryPolicy(
        "none", max_retries=0, label="No recovery",
        description="Simulated agent that stops at the first failure.",
    ),
    "retry": RecoveryPolicy(
        "retry", max_retries=2, label="Blind retry",
        description="Simulated agent that retries any failed call up to twice.",
    ),
    "state_aware": RecoveryPolicy(
        "state_aware", max_retries=2, state_aware=True, label="State-aware",
        description="Simulated agent that checks the operation ledger before retrying a state-changing call.",
    ),
    "llm": RecoveryPolicy(
        "llm", max_retries=0, agent="llm", label="LLM agent",
        description="A real LLM runs the workflow with the scenario's tools and decides how to recover on its own.",
    ),
    "llm_state_aware": RecoveryPolicy(
        "llm_state_aware", max_retries=0, state_aware=True, agent="llm", label="LLM + ledger",
        description="A real LLM that also gets a check_operation_status tool and idempotency guidance.",
    ),
}


def get_policy(name: str) -> RecoveryPolicy:
    try:
        return POLICIES[name]
    except KeyError as exc:
        raise ValueError(f"Unknown policy '{name}'. Choose from {', '.join(POLICIES)}") from exc
