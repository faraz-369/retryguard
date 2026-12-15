from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any
from uuid import uuid4

from retryguard.analysis.report import write_report
from retryguard.models import ExperimentConfig, RunResult, ScenarioSpec
from retryguard.recovery.policies import get_policy
from retryguard.runner.engine import run_scenario
from retryguard.scenarios import load_scenarios
from retryguard.store import RunStore


class RunCache:
    """Small in-memory cache of LLM runs.

    Free LLM tiers allow only ~100 requests a day, so repeating the exact same
    (scenario, policy, seed, model) returns the recorded run, marked ``cached``.
    """

    def __init__(self, ttl_s: float = 6 * 3600, max_items: int = 200):
        self.ttl_s = ttl_s
        self.max_items = max_items
        self._items: dict[str, tuple[float, RunResult]] = {}
        self._lock = threading.Lock()

    @staticmethod
    def key(scenario: ScenarioSpec, policy: str, seed: int, model: str) -> str:
        digest = hashlib.sha256(scenario.model_dump_json().encode()).hexdigest()[:16]
        return f"{scenario.scenario_id}|{digest}|{policy}|{seed}|{model}"

    def get(self, key: str) -> RunResult | None:
        with self._lock:
            item = self._items.get(key)
            if not item or time.time() - item[0] > self.ttl_s:
                self._items.pop(key, None)
                return None
            # A cached run is a new run record (new id) that replays the recorded trace.
            run_id = str(uuid4())
            copy = item[1].model_copy(update={"cached": True, "run_id": run_id}, deep=True)
            for event in copy.events:
                event.run_id = run_id
                event.event_id = str(uuid4())
            return copy

    def put(self, key: str, result: RunResult) -> None:
        with self._lock:
            if len(self._items) >= self.max_items:
                oldest = min(self._items, key=lambda k: self._items[k][0])
                self._items.pop(oldest, None)
            self._items[key] = (time.time(), result)


def run_experiment(
    config: ExperimentConfig,
    scenarios_dir: str | Path = "scenarios",
    output_dir: str | Path | None = None,
    *,
    llm_client: Any = None,
    cache: RunCache | None = None,
    progress: Callable[[int, int], None] | None = None,
    scenarios: dict[str, ScenarioSpec] | None = None,
    store: RunStore | None = None,
    source: str = "cli",
    custom_scenario: dict[str, Any] | None = None,
) -> tuple[list[RunResult], dict[str, Any]]:
    if scenarios is None:
        scenarios = load_scenarios(scenarios_dir)
    missing = set(config.scenario_ids) - set(scenarios)
    if missing:
        raise ValueError(f"Unknown scenario ids: {', '.join(sorted(missing))}")
    if config.trials < 1:
        raise ValueError("trials must be >= 1")
    for policy in config.policies:
        get_policy(policy)  # fail fast on unknown policies

    total = len(config.scenario_ids) * len(config.policies) * config.trials
    results: list[RunResult] = []
    for scenario_id in config.scenario_ids:
        scenario = scenarios[scenario_id]
        for policy in config.policies:
            is_llm = get_policy(policy).agent == "llm"
            for trial in range(config.trials):
                # Trial n uses seed + n: different samples for probabilistic faults,
                # and every run stays reproducible from its seed.
                seed = config.seed + trial
                result = None
                key = None
                if is_llm and cache is not None and llm_client is not None:
                    key = RunCache.key(scenario, policy, seed, f"{llm_client.provider}/{llm_client.model}")
                    result = cache.get(key)
                if result is None:
                    result = run_scenario(scenario, policy, seed=seed, llm_client=llm_client)
                    if key is not None:
                        cache.put(key, result)  # type: ignore[union-attr]
                results.append(result)
                if progress:
                    progress(len(results), total)
    exp_id = config.experiment_id or str(uuid4())
    report = write_report(
        results,
        output_dir or config.output_dir,
        exp_id,
        store=store,
        metadata={
            "scenario_ids": list(config.scenario_ids),
            "policies": list(config.policies),
            "trials": config.trials,
            "seed": config.seed,
            "source": source,
            "custom_scenario": custom_scenario,
        },
    )
    return results, report
