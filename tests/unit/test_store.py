import os

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex, CreateTable

from retryguard.models import RunResult
from retryguard.recovery.policies import POLICIES
from retryguard.runner.engine import run_scenario
from retryguard.scenarios import load_scenarios
from retryguard.store import RunStore, SQLiteRunStore, metadata, normalize_database_url


def _result(run_id="r1", policy="none", success=True):
    return RunResult(
        run_id=run_id, scenario_id="s1", policy=policy, success=success,
        final_state={}, event_count=0, tool_calls=0, retries=0,
        invariant_violations=[], duration_ms=1.0,
    )


def test_sqlite_store_persists_run(tmp_path):
    store = SQLiteRunStore(tmp_path / "retryguard.db")
    store.save_results("e1", [_result()])
    assert store.count_runs("e1") == 1


def _roundtrip(store: RunStore):
    scenario = load_scenarios("scenarios")["payment_timeout_after_commit"]
    results = [run_scenario(scenario, policy) for policy in ("none", "retry", "state_aware")]
    store.save_experiment(
        "exp-1", results, {"experiment_id": "exp-1", "total_runs": 3},
        scenario_ids=[scenario.scenario_id], policies=["none", "retry", "state_aware"],
        trials=1, seed=7, source="test",
    )
    listed = store.list_experiments()
    assert [item["experiment_id"] for item in listed] == ["exp-1"]
    summary = listed[0]
    assert summary["run_count"] == 3 and summary["success_count"] == 2
    assert summary["violation_count"] == 2  # blind retry double-charges

    full = store.get_experiment("exp-1")
    assert full["report"]["total_runs"] == 3
    assert [run["policy"] for run in full["runs"]] == ["none", "retry", "state_aware"]
    assert "events" not in full["runs"][0]

    retry = results[1]
    loaded = store.get_run(retry.run_id)
    assert loaded is not None
    assert [e.sequence for e in loaded.events] == [e.sequence for e in retry.events]
    assert loaded.invariant_violations == retry.invariant_violations
    assert loaded.events[0].event_type == retry.events[0].event_type

    # Saving the same experiment again replaces it instead of duplicating rows.
    store.save_experiment("exp-1", results, {}, scenario_ids=[], policies=[], trials=1, seed=7)
    assert store.count_runs("exp-1") == 3 and store.count_experiments() == 1
    assert store.get_experiment("missing") is None and store.get_run("missing") is None


def test_sqlite_roundtrip_keeps_traces_and_summaries(tmp_path):
    _roundtrip(RunStore(f"sqlite:///{(tmp_path / 'a.db').as_posix()}"))


def test_prune_keeps_only_newest_experiments(tmp_path):
    store = SQLiteRunStore(tmp_path / "a.db", max_experiments=2)
    for n in range(4):
        store.save_results(f"e{n}", [_result(run_id=f"r{n}")])
    ids = [item["experiment_id"] for item in store.list_experiments()]
    assert ids == ["e3", "e2"]
    assert store.count_runs() == 2 and store.get_run("r0") is None


def test_database_urls_from_neon_and_heroku_use_psycopg():
    assert normalize_database_url("postgres://u:p@h/db") == "postgresql+psycopg://u:p@h/db"
    url = "postgresql://u:p@ep-x.neon.tech/db?sslmode=require"
    assert normalize_database_url(url) == "postgresql+psycopg://u:p@ep-x.neon.tech/db?sslmode=require"
    assert normalize_database_url("sqlite:///x.db") == "sqlite:///x.db"


def test_schema_compiles_for_postgres():
    dialect = postgresql.dialect()
    for table in metadata.sorted_tables:
        ddl = str(CreateTable(table).compile(dialect=dialect))
        assert "CREATE TABLE" in ddl
        for index in table.indexes:
            str(CreateIndex(index).compile(dialect=dialect))
    assert "BOOLEAN" in str(CreateTable(metadata.tables["rg_runs"]).compile(dialect=dialect))


@pytest.mark.skipif(not os.getenv("RETRYGUARD_TEST_DATABASE_URL"), reason="needs a Postgres URL")
def test_postgres_roundtrip():
    store = RunStore(os.environ["RETRYGUARD_TEST_DATABASE_URL"])
    metadata.drop_all(store.engine)
    metadata.create_all(store.engine)
    _roundtrip(store)
    assert store.backend == "postgres"


def test_every_policy_result_can_be_stored(tmp_path):
    store = SQLiteRunStore(tmp_path / "a.db")
    scenario = load_scenarios("scenarios")["notification_timeout"]
    simulated = [run_scenario(scenario, name) for name, p in POLICIES.items() if p.agent == "simulated"]
    store.save_results("all", simulated)
    assert store.count_runs("all") == len(simulated)
