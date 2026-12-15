from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from retryguard.evaluation.metrics import summarize_runs
from retryguard.models import RunResult
from retryguard.store import RunStore, SQLiteRunStore


def write_report(
    results: list[RunResult],
    output_dir: str | Path,
    experiment_id: str,
    *,
    store: RunStore | None = None,
    metadata: dict[str, Any] | None = None,
) -> dict[str, Any]:
    output = Path(output_dir)
    output.mkdir(parents=True, exist_ok=True)
    summary = summarize_runs(results)
    payload = {
        "experiment_id": experiment_id,
        "methodology_note": (
            "Results describe the included scenarios and configuration only; "
            "they do not establish production-wide agent reliability."
        ),
        **summary,
    }
    meta = dict(metadata or {})
    meta.setdefault("scenario_ids", sorted({r.scenario_id for r in results}))
    meta.setdefault("policies", sorted({r.policy for r in results}))
    meta.setdefault("trials", 1)
    meta.setdefault("seed", results[0].seed if results else 7)
    (store or SQLiteRunStore(output / "retryguard.db")).save_experiment(experiment_id, results, payload, **meta)
    (output / f"{experiment_id}_summary.json").write_text(
        json.dumps(payload, indent=2), encoding="utf-8"
    )
    with (output / f"{experiment_id}_runs.jsonl").open("w", encoding="utf-8") as handle:
        for result in results:
            handle.write(result.model_dump_json(exclude={"events"}) + "\n")
    for result in results:
        result.events and _write_trace(result, output)
    return payload


def _write_trace(result: RunResult, output: Path) -> None:
    trace_path = output / "traces" / f"{result.run_id}.jsonl"
    trace_path.parent.mkdir(parents=True, exist_ok=True)
    with trace_path.open("w", encoding="utf-8") as handle:
        for event in result.events:
            handle.write(event.model_dump_json() + "\n")
