"""Experiment and run persistence for SQLite (local) and Postgres (hosted).

One SQLAlchemy Core schema runs on both. Locally the default is a SQLite file;
in production set ``DATABASE_URL`` (for example a free Neon or Supabase
Postgres) so history survives restarts and redeploys.
"""
from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Table,
    Text,
    create_engine,
    delete,
    func,
    insert,
    select,
)
from sqlalchemy.engine import Engine

from retryguard.models import RunResult

metadata = MetaData()

# Tables are prefixed so they never collide with the pre-0.5 SQLite schema.
experiments_table = Table(
    "rg_experiments",
    metadata,
    Column("experiment_id", String(100), primary_key=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    Column("source", String(32), nullable=False, default="cli"),
    Column("scenario_ids", Text, nullable=False),  # JSON list
    Column("policies", Text, nullable=False),  # JSON list
    Column("trials", Integer, nullable=False, default=1),
    Column("seed", Integer, nullable=False, default=7),
    Column("run_count", Integer, nullable=False, default=0),
    Column("success_count", Integer, nullable=False, default=0),
    Column("violation_count", Integer, nullable=False, default=0),
    Column("uses_llm", Boolean, nullable=False, default=False),
    Column("custom_scenario", Text),  # JSON spec when the scenario was user-supplied
    Column("report_json", Text, nullable=False),
)
Index("ix_rg_experiments_created", experiments_table.c.created_at)

runs_table = Table(
    "rg_runs",
    metadata,
    Column("run_id", String(64), primary_key=True),
    Column("experiment_id", String(100), ForeignKey("rg_experiments.experiment_id", ondelete="CASCADE"),
           nullable=False, index=True),
    Column("position", Integer, nullable=False, default=0),
    Column("scenario_id", String(140), nullable=False),
    Column("policy", String(32), nullable=False),
    Column("seed", Integer, nullable=False),
    Column("agent", String(16), nullable=False, default="simulated"),
    Column("model", String(200)),
    Column("success", Boolean, nullable=False),
    Column("fault_injected", Boolean, nullable=False),
    Column("tool_calls", Integer, nullable=False),
    Column("retries", Integer, nullable=False),
    Column("violation_count", Integer, nullable=False),
    Column("duration_ms", Float, nullable=False),
    Column("error", Text),
    Column("result_json", Text, nullable=False),  # RunResult without events
)

events_table = Table(
    "rg_events",
    metadata,
    Column("event_id", String(64), primary_key=True),
    Column("run_id", String(64), ForeignKey("rg_runs.run_id", ondelete="CASCADE"), nullable=False),
    Column("sequence", Integer, nullable=False),
    Column("timestamp", String(40), nullable=False),
    Column("event_type", String(40), nullable=False),
    Column("step", Integer, nullable=False),
    Column("name", String(200), nullable=False),
    Column("details_json", Text, nullable=False),
)
Index("ix_rg_events_run_sequence", events_table.c.run_id, events_table.c.sequence)


def normalize_database_url(url: str) -> str:
    """Accept the URLs Neon/Supabase/Heroku print and select the psycopg 3 driver."""
    url = url.strip()
    if url.startswith("postgres://"):
        url = "postgresql://" + url[len("postgres://"):]
    if url.startswith("postgresql://"):
        url = "postgresql+psycopg://" + url[len("postgresql://"):]
    return url


def _redacted(url: str) -> str:
    if "@" not in url:
        return url
    scheme, rest = url.split("://", 1)
    return f"{scheme}://***@{rest.split('@', 1)[1]}"


class RunStore:
    """Persistence for experiments, runs and their event traces."""

    def __init__(self, url: str, *, max_experiments: int | None = None):
        self.url = normalize_database_url(url)
        self.max_experiments = max_experiments
        kwargs: dict[str, Any] = {"future": True}
        if self.url.startswith("sqlite"):
            path = self.url.split("///", 1)[-1]
            if path and path != ":memory:":
                Path(path).parent.mkdir(parents=True, exist_ok=True)
        else:
            # Serverless Postgres (Neon) closes idle connections; check before use.
            kwargs.update(pool_pre_ping=True, pool_recycle=300, pool_size=3, max_overflow=2)
        self.engine: Engine = create_engine(self.url, **kwargs)
        if self.url.startswith("sqlite"):
            from sqlalchemy import event

            @event.listens_for(self.engine, "connect")
            def _fk_on(dbapi_connection, _record):  # noqa: ANN001
                dbapi_connection.execute("PRAGMA foreign_keys = ON")

        metadata.create_all(self.engine)

    @property
    def backend(self) -> str:
        return "postgres" if self.url.startswith("postgresql") else "sqlite"

    @property
    def display_url(self) -> str:
        return _redacted(self.url)

    # ---- writes -------------------------------------------------------------

    def save_experiment(
        self,
        experiment_id: str,
        results: list[RunResult],
        report: dict[str, Any],
        *,
        scenario_ids: list[str],
        policies: list[str],
        trials: int,
        seed: int,
        source: str = "cli",
        custom_scenario: dict[str, Any] | None = None,
    ) -> None:
        now = datetime.now(timezone.utc)
        with self.engine.begin() as conn:
            # Replace semantics, portable across SQLite and Postgres.
            conn.execute(delete(experiments_table).where(experiments_table.c.experiment_id == experiment_id))
            conn.execute(insert(experiments_table).values(
                experiment_id=experiment_id,
                created_at=now,
                source=source,
                scenario_ids=json.dumps(scenario_ids),
                policies=json.dumps(policies),
                trials=trials,
                seed=seed,
                run_count=len(results),
                success_count=sum(r.success for r in results),
                violation_count=sum(len(r.invariant_violations) for r in results),
                uses_llm=any(r.agent == "llm" for r in results),
                custom_scenario=json.dumps(custom_scenario) if custom_scenario else None,
                report_json=json.dumps(report, default=str),
            ))
            self._insert_runs(conn, experiment_id, results)
        if self.max_experiments:
            self.prune(self.max_experiments)

    def save_results(self, experiment_id: str, results: list[RunResult]) -> None:
        """Backwards-compatible helper: store runs under a minimal experiment row."""
        self.save_experiment(
            experiment_id,
            results,
            {"experiment_id": experiment_id},
            scenario_ids=sorted({r.scenario_id for r in results}),
            policies=sorted({r.policy for r in results}),
            trials=1,
            seed=results[0].seed if results else 7,
        )

    def _insert_runs(self, conn, experiment_id: str, results: list[RunResult]) -> None:  # noqa: ANN001
        run_ids = [r.run_id for r in results]
        if run_ids:
            conn.execute(delete(events_table).where(events_table.c.run_id.in_(run_ids)))
            conn.execute(delete(runs_table).where(runs_table.c.run_id.in_(run_ids)))
        run_rows, event_rows = [], []
        for position, result in enumerate(results):
            run_rows.append({
                "run_id": result.run_id,
                "experiment_id": experiment_id,
                "position": position,
                "scenario_id": result.scenario_id,
                "policy": result.policy,
                "seed": result.seed,
                "agent": result.agent,
                "model": result.model,
                "success": result.success,
                "fault_injected": result.fault_injected,
                "tool_calls": result.tool_calls,
                "retries": result.retries,
                "violation_count": len(result.invariant_violations),
                "duration_ms": result.duration_ms,
                "error": result.error,
                "result_json": result.model_dump_json(exclude={"events"}),
            })
            for event in result.events:
                event_rows.append({
                    "event_id": event.event_id,
                    "run_id": event.run_id,
                    "sequence": event.sequence,
                    "timestamp": event.timestamp.isoformat(),
                    "event_type": event.event_type.value,
                    "step": event.step,
                    "name": event.name,
                    "details_json": json.dumps(event.details, default=str),
                })
        if run_rows:
            conn.execute(insert(runs_table), run_rows)
        if event_rows:
            conn.execute(insert(events_table), event_rows)

    def prune(self, keep: int) -> int:
        """Delete the oldest experiments beyond ``keep`` (free databases are small)."""
        with self.engine.begin() as conn:
            stale = conn.execute(
                select(experiments_table.c.experiment_id)
                .order_by(experiments_table.c.created_at.desc())
                .offset(keep)
            ).scalars().all()
            if not stale:
                return 0
            run_ids = conn.execute(
                select(runs_table.c.run_id).where(runs_table.c.experiment_id.in_(stale))
            ).scalars().all()
            if run_ids:
                conn.execute(delete(events_table).where(events_table.c.run_id.in_(run_ids)))
                conn.execute(delete(runs_table).where(runs_table.c.run_id.in_(run_ids)))
            conn.execute(delete(experiments_table).where(experiments_table.c.experiment_id.in_(stale)))
            return len(stale)

    # ---- reads --------------------------------------------------------------

    def count_runs(self, experiment_id: str | None = None) -> int:
        query = select(func.count()).select_from(runs_table)
        if experiment_id is not None:
            query = query.where(runs_table.c.experiment_id == experiment_id)
        with self.engine.connect() as conn:
            return int(conn.execute(query).scalar_one())

    def count_experiments(self) -> int:
        with self.engine.connect() as conn:
            return int(conn.execute(select(func.count()).select_from(experiments_table)).scalar_one())

    @staticmethod
    def _summary(row: Any) -> dict[str, Any]:
        created = row.created_at
        if created is not None and created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)  # SQLite drops tz info
        custom = json.loads(row.custom_scenario) if row.custom_scenario else None
        return {
            "experiment_id": row.experiment_id,
            "created_at": created.isoformat() if created else None,
            "source": row.source,
            "scenario_ids": json.loads(row.scenario_ids),
            "scenario_names": [custom.get("name", "Custom scenario")] if custom else None,
            "policies": json.loads(row.policies),
            "trials": row.trials,
            "seed": row.seed,
            "run_count": row.run_count,
            "success_count": row.success_count,
            "violation_count": row.violation_count,
            "uses_llm": bool(row.uses_llm),
            "custom": custom is not None,
        }

    def list_experiments(self, limit: int = 20, offset: int = 0) -> list[dict[str, Any]]:
        query = (
            select(experiments_table)
            .order_by(experiments_table.c.created_at.desc())
            .limit(limit)
            .offset(offset)
        )
        with self.engine.connect() as conn:
            return [self._summary(row) for row in conn.execute(query)]

    def get_experiment(self, experiment_id: str) -> dict[str, Any] | None:
        with self.engine.connect() as conn:
            row = conn.execute(
                select(experiments_table).where(experiments_table.c.experiment_id == experiment_id)
            ).first()
            if row is None:
                return None
            runs = conn.execute(
                select(runs_table.c.result_json)
                .where(runs_table.c.experiment_id == experiment_id)
                .order_by(runs_table.c.position)
            ).scalars().all()
        payload = self._summary(row)
        payload["report"] = json.loads(row.report_json)
        payload["custom_scenario"] = json.loads(row.custom_scenario) if row.custom_scenario else None
        payload["runs"] = [json.loads(item) for item in runs]
        return payload

    def get_run(self, run_id: str) -> RunResult | None:
        with self.engine.connect() as conn:
            result_json = conn.execute(
                select(runs_table.c.result_json).where(runs_table.c.run_id == run_id)
            ).scalar_one_or_none()
            if result_json is None:
                return None
            events = conn.execute(
                select(events_table).where(events_table.c.run_id == run_id).order_by(events_table.c.sequence)
            ).all()
        data = json.loads(result_json)
        data["events"] = [
            {
                "event_id": e.event_id,
                "run_id": e.run_id,
                "sequence": e.sequence,
                "timestamp": e.timestamp,
                "event_type": e.event_type,
                "step": e.step,
                "name": e.name,
                "details": json.loads(e.details_json),
            }
            for e in events
        ]
        return RunResult.model_validate(data)


class SQLiteRunStore(RunStore):
    """Backwards-compatible constructor that takes a file path."""

    def __init__(self, path: str | Path = "results/retryguard.db", **kwargs: Any):
        super().__init__(f"sqlite:///{Path(path).as_posix()}", **kwargs)


_stores: dict[str, RunStore] = {}
_stores_lock = threading.Lock()


def get_store(default_sqlite_path: str | Path) -> RunStore:
    """Return a shared store: ``DATABASE_URL`` if set, else a SQLite file."""
    url = os.getenv("DATABASE_URL") or f"sqlite:///{Path(default_sqlite_path).as_posix()}"
    keep = int(os.getenv("RETRYGUARD_MAX_STORED_EXPERIMENTS", "500"))
    with _stores_lock:
        if url not in _stores:
            _stores[url] = RunStore(url, max_experiments=keep)
        return _stores[url]
