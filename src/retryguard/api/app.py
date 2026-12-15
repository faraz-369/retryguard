from __future__ import annotations

import json
import logging
import os
import secrets
import sys
import time
import uuid
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from pydantic import BaseModel, Field

from retryguard import __version__
from retryguard.agents.llm_client import LLMError, get_default_client, llm_status
from retryguard.experiment import RunCache, run_experiment
from retryguard.jobs import JobManager
from retryguard.models import ExperimentConfig
from retryguard.recovery.policies import POLICIES, get_policy
from retryguard.runner.engine import run_scenario
from retryguard.scenarios import load_scenarios
from retryguard.scenarios.builder import CustomScenarioRequest, build_custom_scenario
from retryguard.store import get_store

PROJECT_ROOT = Path(__file__).resolve().parents[3]

def _default_project_dir(name: str) -> Path:
    """Prefer the working repository (Render/Docker), then the source checkout."""
    working_path = Path.cwd() / name
    source_path = PROJECT_ROOT / name
    if working_path.exists():
        return working_path.resolve()
    return source_path.resolve()


SCENARIOS_DIR = Path(os.getenv("RETRYGUARD_SCENARIOS_DIR") or _default_project_dir("scenarios")).resolve()
RESULTS_DIR = Path(os.getenv("RETRYGUARD_RESULTS_DIR") or _default_project_dir("results")).resolve()
# Free LLM tiers allow ~10 requests/minute; one LLM run makes ~5-8 requests.
LLM_MAX_RUNS_PER_JOB = int(os.getenv("RETRYGUARD_LLM_MAX_RUNS_PER_JOB", "4"))

JOBS = JobManager()
LLM_CACHE = RunCache()


def store():
    """Experiment history: DATABASE_URL (e.g. free Neon Postgres) or a local SQLite file."""
    return get_store(RESULTS_DIR / "retryguard.db")

app = FastAPI(
    title="RetryGuard API",
    version=__version__,
    description=(
        "Reproducible fault-injection and recovery experiments for AI-agent workflows. "
        "This API runs the included deterministic simulator; it does not execute arbitrary user code."
    ),
    docs_url="/docs",
    redoc_url="/redoc",
)

class _StderrJsonHandler(logging.Handler):
    """Writes to the current sys.stderr (hosting log collectors read stderr)."""

    def emit(self, record: logging.LogRecord) -> None:
        sys.stderr.write(self.format(record) + "\n")


access_log = logging.getLogger("retryguard.access")
if not access_log.handlers:
    _handler = _StderrJsonHandler()
    _handler.setFormatter(logging.Formatter("%(message)s"))
    access_log.addHandler(_handler)
    access_log.setLevel(logging.INFO)
    access_log.propagate = False

_REQUEST_ID_CHARS = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_")


@app.middleware("http")
async def request_log(request: Request, call_next):
    """One JSON line per request (method, path, status, duration, request id). Never logs bodies or keys."""
    incoming = request.headers.get("x-request-id", "")
    request_id = incoming if 0 < len(incoming) <= 64 and set(incoming) <= _REQUEST_ID_CHARS else uuid.uuid4().hex
    started = time.perf_counter()
    status = 500
    try:
        response = await call_next(request)
        status = response.status_code
        response.headers["X-Request-ID"] = request_id
        return response
    finally:
        access_log.info(json.dumps({
            "event": "request",
            "request_id": request_id,
            "method": request.method,
            "path": request.url.path,
            "status": status,
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
        }))


class RunRequest(BaseModel):
    scenario_id: str = Field(min_length=1, max_length=100)
    policy: str = Field(default="none", min_length=1, max_length=32)
    seed: int = Field(default=7, ge=0, le=2_147_483_647)


class ExperimentRequest(BaseModel):
    scenario_ids: list[str] = Field(default_factory=list, max_length=10)
    custom_scenario: CustomScenarioRequest | None = Field(
        default=None, description="A scenario from the dashboard builder; replaces scenario_ids."
    )
    policies: list[str] = Field(
        default_factory=lambda: ["none", "retry", "state_aware"], min_length=1, max_length=len(POLICIES)
    )
    trials: int = Field(default=1, ge=1, le=25)
    seed: int = Field(default=7, ge=0, le=2_147_483_647)
    include_events: bool = Field(
        default=True, description="Return each run's full event trace so any run can be inspected."
    )


def require_api_key(
    x_api_key: Annotated[str | None, Header(alias="X-API-Key")] = None,
) -> None:
    """Require a shared secret when configured, and fail closed in production."""
    expected = os.getenv("RETRYGUARD_API_KEY")
    environment = os.getenv("APP_ENV", "development").lower()

    if not expected:
        if environment in {"production", "prod"}:
            raise HTTPException(
                status_code=503,
                detail="API authentication is not configured. Set RETRYGUARD_API_KEY on the server.",
            )
        return

    if not x_api_key or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="Missing or invalid API key")


@app.get("/")
def root():
    return {
        "service": "retryguard",
        "version": __version__,
        "docs": "/docs",
        "health": "/health",
    }


@app.get("/health")
def health():
    # Keep health checks unauthenticated so the hosting provider can probe service health.
    # The LLM block names the provider and model only; it never includes secrets.
    try:
        llm = llm_status()
    except LLMError as exc:
        llm = {"configured": False, "error": str(exc)}
    try:
        db = store()
        storage = {"backend": db.backend, "persistent": db.backend == "postgres"}
    except Exception as exc:  # noqa: BLE001 - health must answer even if the database is down
        storage = {"backend": "unavailable", "persistent": False, "error": type(exc).__name__}
    return {"status": "ok", "service": "retryguard", "version": __version__, "llm": llm, "storage": storage}


def _llm_policies(policies: list[str]) -> list[str]:
    return [name for name in policies if get_policy(name).agent == "llm"]


def _require_llm():
    try:
        return get_default_client()
    except LLMError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get("/policies", dependencies=[Depends(require_api_key)])
def list_policies():
    try:
        llm_ready = llm_status()["configured"]
    except LLMError:
        llm_ready = False
    return [
        {
            "policy_id": policy.name,
            "label": policy.label,
            "description": policy.description,
            "agent": policy.agent,
            "available": policy.agent != "llm" or llm_ready,
        }
        for policy in POLICIES.values()
    ]


@app.get("/scenarios", dependencies=[Depends(require_api_key)])
def list_scenarios():
    scenarios = load_scenarios(SCENARIOS_DIR)
    return [
        {
            "scenario_id": scenario.scenario_id,
            "name": scenario.name,
            "description": scenario.description,
            "tags": scenario.tags,
            "fault_kind": scenario.fault.kind if scenario.fault else None,
            "action_count": len(scenario.initial_state.get("actions", [])),
        }
        for scenario in scenarios.values()
    ]


@app.get("/scenarios/{scenario_id}", dependencies=[Depends(require_api_key)])
def get_scenario(scenario_id: str):
    scenario = load_scenarios(SCENARIOS_DIR).get(scenario_id)
    if scenario is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    return scenario.model_dump(mode="json")


@app.post("/runs", dependencies=[Depends(require_api_key)])
def create_run(request: RunRequest):
    scenarios = load_scenarios(SCENARIOS_DIR)
    scenario = scenarios.get(request.scenario_id)
    if scenario is None:
        raise HTTPException(status_code=404, detail="Scenario not found")
    try:
        policy = get_policy(request.policy)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if policy.agent != "llm":
        return run_scenario(scenario, request.policy, seed=request.seed).model_dump(mode="json")

    client = _require_llm()
    key = RunCache.key(scenario, request.policy, request.seed, f"{client.provider}/{client.model}")
    result = LLM_CACHE.get(key)
    if result is None:
        try:
            result = run_scenario(scenario, request.policy, seed=request.seed, llm_client=client)
        except LLMError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        LLM_CACHE.put(key, result)
    return result.model_dump(mode="json")


def _resolve_scenarios(request: ExperimentRequest):
    """Return (scenario_ids, scenarios, custom_spec_json) for an experiment request."""
    if request.custom_scenario is not None:
        if request.scenario_ids:
            raise HTTPException(status_code=400, detail="Send either scenario_ids or custom_scenario, not both.")
        spec = build_custom_scenario(request.custom_scenario)
        return [spec.scenario_id], {spec.scenario_id: spec}, {
            "builder": request.custom_scenario.model_dump(mode="json"),
            "spec": spec.model_dump(mode="json"),
            "name": spec.name,
        }
    if not request.scenario_ids:
        raise HTTPException(status_code=400, detail="Choose at least one scenario.")
    scenarios = load_scenarios(SCENARIOS_DIR)
    missing = sorted(set(request.scenario_ids) - set(scenarios))
    if missing:
        raise HTTPException(status_code=404, detail=f"Unknown scenario ids: {', '.join(missing)}")
    return request.scenario_ids, scenarios, None


def _experiment_payload(results, report, include_events: bool) -> dict:
    return {
        "report": report,
        "run_count": len(results),
        "runs": [
            result.model_dump(mode="json", exclude=None if include_events else {"events"})
            for result in results
        ],
    }


@app.post("/experiments", dependencies=[Depends(require_api_key)])
def create_experiment(request: ExperimentRequest):
    try:
        if _llm_policies(request.policies):
            raise HTTPException(
                status_code=400,
                detail="LLM policies run in the background: use POST /jobs and poll GET /jobs/{job_id}.",
            )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    scenario_ids, scenarios, custom = _resolve_scenarios(request)
    config = ExperimentConfig(
        scenario_ids=scenario_ids,
        policies=request.policies,
        trials=request.trials,
        seed=request.seed,
        output_dir=str(RESULTS_DIR),
    )
    try:
        results, report = run_experiment(
            config, SCENARIOS_DIR, RESULTS_DIR,
            scenarios=scenarios, store=store(), source="dashboard", custom_scenario=custom,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return _experiment_payload(results, report, request.include_events)


@app.post("/jobs", status_code=202, dependencies=[Depends(require_api_key)])
def create_job(request: ExperimentRequest):
    """Queue an experiment that may include LLM policies. Poll GET /jobs/{job_id}."""
    try:
        llm_policies = _llm_policies(request.policies)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    scenario_ids, scenarios, custom = _resolve_scenarios(request)

    client = None
    if llm_policies:
        client = _require_llm()
        llm_runs = len(scenario_ids) * len(llm_policies) * request.trials
        if llm_runs > LLM_MAX_RUNS_PER_JOB:
            raise HTTPException(
                status_code=400,
                detail=(
                    f"This job would make {llm_runs} LLM runs; the free-tier demo allows "
                    f"{LLM_MAX_RUNS_PER_JOB} per job. Use fewer trials or LLM policies."
                ),
            )
        if JOBS.active_count() >= 3:
            raise HTTPException(status_code=429, detail="Several LLM jobs are already queued. Try again in a minute.")

    config = ExperimentConfig(
        scenario_ids=scenario_ids,
        policies=request.policies,
        trials=request.trials,
        seed=request.seed,
        output_dir=str(RESULTS_DIR),
    )
    include_events = request.include_events
    db = store()

    def work(progress):
        results, report = run_experiment(
            config, SCENARIOS_DIR, RESULTS_DIR, llm_client=client, cache=LLM_CACHE, progress=progress,
            scenarios=scenarios, store=db, source="dashboard", custom_scenario=custom,
        )
        return _experiment_payload(results, report, include_events)

    total = len(scenario_ids) * len(request.policies) * request.trials
    try:
        return JOBS.submit(work, total)
    except RuntimeError as exc:
        raise HTTPException(status_code=429, detail=str(exc)) from exc


@app.get("/jobs/{job_id}", dependencies=[Depends(require_api_key)])
def get_job(job_id: str):
    job = JOBS.view(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found or expired")
    return job


@app.post("/scenarios/preview", dependencies=[Depends(require_api_key)])
def preview_custom_scenario(request: CustomScenarioRequest):
    """Validate a builder scenario and return the exact spec that would run."""
    return build_custom_scenario(request).model_dump(mode="json")


@app.get("/experiments", dependencies=[Depends(require_api_key)])
def list_experiments(limit: int = Query(default=20, ge=1, le=100), offset: int = Query(default=0, ge=0)):
    db = store()
    return {
        "items": db.list_experiments(limit=limit, offset=offset),
        "total": db.count_experiments(),
        "storage": db.backend,
    }


@app.get("/experiments/{experiment_id}", dependencies=[Depends(require_api_key)])
def get_experiment(experiment_id: str):
    """A saved experiment with its report and runs (traces load per run via GET /runs/{run_id})."""
    experiment = store().get_experiment(experiment_id)
    if experiment is None:
        raise HTTPException(status_code=404, detail="Experiment not found. It may have been pruned.")
    return experiment


@app.get("/runs/{run_id}", dependencies=[Depends(require_api_key)])
def get_run(run_id: str):
    run = store().get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Run not found")
    return run.model_dump(mode="json")
