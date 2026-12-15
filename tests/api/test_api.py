from fastapi.testclient import TestClient

from retryguard.api.app import app

client = TestClient(app)


def test_health_endpoint():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_scenarios_endpoint_lists_shipped_scenarios():
    response = client.get("/scenarios")
    assert response.status_code == 200
    scenario_ids = {item["scenario_id"] for item in response.json()}
    assert {
        "order_malformed_response",
        "notification_timeout",
        "malformed_transform",
    }.issubset(scenario_ids)


def test_run_endpoint_executes_retry_policy():
    response = client.post(
        "/runs", json={"scenario_id": "notification_timeout", "policy": "retry"}
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["success"] is True
    assert payload["retries"] == 1
    assert payload["events"]


def test_run_endpoint_returns_404_for_unknown_scenario():
    response = client.post("/runs", json={"scenario_id": "missing"})
    assert response.status_code == 404


def test_run_endpoint_returns_400_for_unknown_policy():
    response = client.post(
        "/runs", json={"scenario_id": "notification_timeout", "policy": "magic"}
    )
    assert response.status_code == 400


def test_experiment_endpoint_writes_report(tmp_path, monkeypatch):
    from retryguard.api import app as api_module
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("RETRYGUARD_API_KEY", raising=False)
    response = client.post(
        "/experiments",
        json={
            "scenario_ids": ["notification_timeout"],
            "policies": ["retry"],
            "trials": 1,
        },
    )
    assert response.status_code == 200
    assert response.json()["run_count"] == 1
    assert len(response.json()["runs"]) == 1
    summaries = list(tmp_path.glob("*_summary.json"))
    assert len(summaries) == 1


def test_production_api_fails_closed_without_api_key(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("RETRYGUARD_API_KEY", raising=False)
    response = client.get("/scenarios")
    assert response.status_code == 503


def test_api_key_is_required_when_configured(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("RETRYGUARD_API_KEY", "test-secret")
    assert client.get("/scenarios").status_code == 401
    assert client.get("/scenarios", headers={"X-API-Key": "wrong"}).status_code == 401
    response = client.get("/scenarios", headers={"X-API-Key": "test-secret"})
    assert response.status_code == 200


def test_scenario_detail_endpoint_returns_full_spec(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("RETRYGUARD_API_KEY", raising=False)
    response = client.get("/scenarios/payment_timeout_after_commit")
    assert response.status_code == 200
    payload = response.json()
    assert payload["fault"]["kind"] == "timeout_after_commit"
    assert payload["initial_state"]["actions"]
    assert payload["invariants"]
    assert client.get("/scenarios/missing").status_code == 404


def test_experiment_returns_events_and_confidence_interval(tmp_path, monkeypatch):
    from retryguard.api import app as api_module
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("RETRYGUARD_API_KEY", raising=False)
    response = client.post(
        "/experiments",
        json={"scenario_ids": ["flaky_notification"], "policies": ["retry"], "trials": 5},
    )
    assert response.status_code == 200
    payload = response.json()
    assert all(run["events"] for run in payload["runs"])
    assert len({run["seed"] for run in payload["runs"]}) == 5
    low, high = payload["report"]["by_policy"]["retry"]["success_rate_ci95"]
    assert 0 <= low <= high <= 1

    slim = client.post(
        "/experiments",
        json={"scenario_ids": ["flaky_notification"], "policies": ["retry"], "include_events": False},
    )
    assert "events" not in slim.json()["runs"][0]


def test_root_points_to_docs():
    assert client.get("/").json()["docs"] == "/docs"


def _clear_auth(monkeypatch):
    monkeypatch.delenv("APP_ENV", raising=False)
    monkeypatch.delenv("RETRYGUARD_API_KEY", raising=False)


def _wait_for_job(job_id, timeout=10):
    import time

    deadline = time.time() + timeout
    while time.time() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["status"] in {"succeeded", "failed"}:
            return job
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_policies_report_llm_unavailable_without_a_key(monkeypatch):
    _clear_auth(monkeypatch)
    for name in ["GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "RETRYGUARD_LLM_API_KEY",
                 "RETRYGUARD_LLM_PROVIDER"]:
        monkeypatch.delenv(name, raising=False)
    policies = {p["policy_id"]: p for p in client.get("/policies").json()}
    assert policies["state_aware"]["available"] is True
    assert policies["llm"]["available"] is False
    assert client.get("/health").json()["llm"]["configured"] is False


def test_llm_job_without_a_key_is_rejected_clearly(monkeypatch):
    from retryguard.agents import llm_client

    _clear_auth(monkeypatch)
    for name in ["GROQ_API_KEY", "GEMINI_API_KEY", "OPENROUTER_API_KEY", "RETRYGUARD_LLM_API_KEY"]:
        monkeypatch.delenv(name, raising=False)
    llm_client.reset_default_client()
    response = client.post("/jobs", json={"scenario_ids": ["payment_timeout_after_commit"], "policies": ["llm"]})
    assert response.status_code == 503
    assert "GROQ_API_KEY" in response.json()["detail"]


def test_sync_experiments_point_llm_policies_to_jobs(monkeypatch):
    _clear_auth(monkeypatch)
    response = client.post("/experiments", json={"scenario_ids": ["notification_timeout"], "policies": ["llm"]})
    assert response.status_code == 400 and "/jobs" in response.json()["detail"]


def test_simulated_job_runs_in_background(tmp_path, monkeypatch):
    from retryguard.api import app as api_module

    _clear_auth(monkeypatch)
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    response = client.post("/jobs", json={"scenario_ids": ["order_malformed_response"], "trials": 2})
    assert response.status_code == 202
    job = _wait_for_job(response.json()["job_id"])
    assert job["status"] == "succeeded"
    assert job["result"]["run_count"] == 6
    assert job["progress"] == {"completed": 6, "total": 6}
    assert client.get("/jobs/missing").status_code == 404


def test_llm_job_runs_with_a_scripted_model_and_caches(tmp_path, monkeypatch):
    from retryguard.agents.llm_client import ScriptedClient, scripted_call
    from retryguard.api import app as api_module
    from retryguard.experiment import RunCache

    _clear_auth(monkeypatch)
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    monkeypatch.setattr(api_module, "LLM_CACHE", RunCache())
    scripted = ScriptedClient([
        scripted_call("send_notification", operation_id="notification-42"),
        scripted_call("send_notification", operation_id="notification-42"),
        scripted_call("mark_complete"),
    ])
    monkeypatch.setattr(api_module, "get_default_client", lambda: scripted)
    body = {"scenario_ids": ["notification_timeout"], "policies": ["none", "retry", "state_aware", "llm"]}

    first = _wait_for_job(client.post("/jobs", json=body).json()["job_id"])
    assert first["status"] == "succeeded", first["error"]
    llm_run = next(run for run in first["result"]["runs"] if run["policy"] == "llm")
    assert llm_run["agent"] == "llm" and llm_run["success"] and not llm_run["cached"]

    second = _wait_for_job(client.post("/jobs", json=body).json()["job_id"])
    cached = next(run for run in second["result"]["runs"] if run["policy"] == "llm")
    assert cached["cached"] is True


def test_llm_job_size_is_capped(monkeypatch):
    from retryguard.agents.llm_client import ScriptedClient
    from retryguard.api import app as api_module

    _clear_auth(monkeypatch)
    monkeypatch.setattr(api_module, "get_default_client", lambda: ScriptedClient([]))
    response = client.post("/jobs", json={
        "scenario_ids": ["notification_timeout"], "policies": ["llm", "llm_state_aware"], "trials": 3,
    })
    assert response.status_code == 400 and "allows" in response.json()["detail"]


def test_experiments_are_saved_and_shareable(tmp_path, monkeypatch):
    from retryguard.api import app as api_module

    _clear_auth(monkeypatch)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    created = client.post("/experiments", json={
        "scenario_ids": ["payment_timeout_after_commit"], "policies": ["retry", "state_aware"]}).json()
    exp_id = created["report"]["experiment_id"]

    history = client.get("/experiments").json()
    assert history["storage"] == "sqlite" and history["total"] >= 1
    assert history["items"][0]["experiment_id"] == exp_id
    assert history["items"][0]["violation_count"] == 2

    saved = client.get(f"/experiments/{exp_id}").json()
    assert [run["policy"] for run in saved["runs"]] == ["retry", "state_aware"]
    run_id = saved["runs"][0]["run_id"]
    trace = client.get(f"/runs/{run_id}").json()
    assert trace["events"] and trace["run_id"] == run_id
    assert client.get("/experiments/nope").status_code == 404
    assert client.get("/runs/nope").status_code == 404
    assert client.get("/health").json()["storage"]["backend"] == "sqlite"


def test_custom_scenario_preview_and_experiment(tmp_path, monkeypatch):
    from retryguard.api import app as api_module

    _clear_auth(monkeypatch)
    monkeypatch.setattr(api_module, "RESULTS_DIR", tmp_path)
    builder = {
        "name": "Status update, then a stale reply",
        "steps": [{"tool": "update_order_status", "order_id": "order-3", "status": "shipped"},
                  {"tool": "mark_complete"}],
        "fault": {"tool_name": "update_order_status", "kind": "repeat_response"},
    }
    preview = client.post("/scenarios/preview", json=builder)
    assert preview.status_code == 200 and preview.json()["fault"]["kind"] == "repeat_response"
    bad = client.post("/scenarios/preview", json={**builder, "steps": [{"tool": "delete_db"}]})
    assert bad.status_code == 422

    result = client.post("/experiments", json={"custom_scenario": builder, "policies": ["none", "state_aware"]})
    assert result.status_code == 200, result.text
    exp_id = result.json()["report"]["experiment_id"]
    saved = client.get(f"/experiments/{exp_id}").json()
    assert saved["custom"] is True and saved["custom_scenario"]["builder"]["name"] == builder["name"]
    assert saved["scenario_names"] == [builder["name"]]

    both = client.post("/experiments", json={"custom_scenario": builder, "scenario_ids": ["notification_timeout"]})
    assert both.status_code == 400
    assert client.post("/experiments", json={"policies": ["none"]}).status_code == 400


def test_requests_get_a_request_id_and_one_json_log_line(capsys):
    import json as _json

    response = client.get("/health", headers={"X-Request-ID": "demo-123"})
    assert response.headers["X-Request-ID"] == "demo-123"
    generated = client.get("/health", headers={"X-Request-ID": "bad id with spaces\n"})
    assert generated.headers["X-Request-ID"] != "bad id with spaces\n"
    lines = [line for line in capsys.readouterr().err.splitlines() if '"event": "request"' in line]
    record = _json.loads(lines[0])
    assert record["request_id"] == "demo-123" and record["path"] == "/health" and record["status"] == 200
    assert "x-api-key" not in lines[0].lower()
