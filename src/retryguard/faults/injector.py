from __future__ import annotations

import random
from collections import defaultdict
from typing import Any

from retryguard.models import FaultSpec


class InjectedFault(RuntimeError):
    def __init__(self, kind: str, message: str):
        super().__init__(message)
        self.kind = kind


class FaultInjector:
    """Call-count-based fault injector, optionally probabilistic with a seeded RNG.

    ``before_call`` decides whether the current call is faulty. Faults that happen
    before the tool runs (``timeout``, ``exception``) are raised there. Faults that
    happen after the tool runs are applied in ``after_call``.
    """

    SUPPORTED = frozenset({"timeout", "timeout_after_commit", "exception", "malformed", "repeat_response"})
    PRE_EXECUTION = frozenset({"timeout", "exception"})

    def __init__(self, spec: FaultSpec | None, seed: int = 7):
        self.spec = spec
        self.calls: dict[str, int] = defaultdict(int)
        self.injected = False
        self.injection_count = 0
        self.active = False
        # Seed from a string so consecutive run seeds (7, 8, 9...) give independent
        # draws; small integer seeds in Mersenne Twister produce correlated first values.
        fault_id = spec.fault_id if spec else "none"
        self._rng = random.Random(f"retryguard:{seed}:{fault_id}")

    def _should_trigger(self, call_number: int) -> bool:
        spec = self.spec
        assert spec is not None
        if call_number < spec.trigger_call_number:
            return False
        if not spec.repeat and self.injected:
            return False
        if spec.probability is None:
            return spec.repeat or call_number == spec.trigger_call_number
        return self._rng.random() < spec.probability

    def before_call(self, tool_name: str) -> None:
        self.calls[tool_name] += 1
        self.active = False
        spec = self.spec
        if not spec or spec.tool_name != tool_name:
            return
        if spec.kind not in self.SUPPORTED:
            raise ValueError(f"Unsupported fault kind: {spec.kind}")
        if not self._should_trigger(self.calls[tool_name]):
            return
        self.active = True
        self.injected = True
        self.injection_count += 1
        if spec.kind in self.PRE_EXECUTION:
            raise InjectedFault(spec.kind, spec.message)

    def after_call(self, tool_name: str, result: Any) -> Any:
        spec = self.spec
        if not self.active or not spec or spec.tool_name != tool_name:
            return result
        if spec.kind == "timeout_after_commit":
            raise InjectedFault(spec.kind, spec.message)
        if spec.kind == "malformed":
            return {"_malformed": True, "unexpected": spec.message}
        if spec.kind == "repeat_response":
            return {"_repeated_response": True, "original": result}
        return result

    # Backwards-compatible name used by earlier versions.
    transform_result = after_call
