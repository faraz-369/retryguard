# RetryGuard

**First Watch the video how RetryGuard Work👇🏿**
https://youtu.be/ae_u0cYyNzc

**Reproduce the failure. Find the broken invariant. Prove the recovery.**

RetryGuard injects real-world failures into multi-step agent workflows (a payment that times out *after* it was captured, a malformed or stale tool response) and measures what each recovery strategy does about it: a rule-based policy or a real LLM. It records every tool call and state change, checks explicit invariants such as "charge the customer once", and points to the exact event where a guarantee broke.

**Live demo:** https://retryguard.vercel.app/ · **API docs:** https://retryguard.onrender.com/docs

The free API instance sleeps when idle, so the first load can take up to a minute.

![Dashboard: metrics, how it works, experiment studio and policy comparison](docs/images/dashboard.png)

## The 60-second version

A payment gateway charges the card, then the response times out. What does the agent do?

| Policy | Outcome | What happened |
| --- | --- | --- |
| No recovery | Failed safely | Stops on the error. Nothing duplicated, task not done. |
| Blind retry | **Success, but unsafe** | Retries the charge: the customer pays twice (`total_charged` 99.98 instead of 49.99). |
| State-aware | Success | Checks the idempotency ledger, sees the charge applied, and moves on. |
| LLM agent | Measured live | A real model (Groq `gpt-oss-20b` by default) gets the same tools and the error message, nothing else. |
| LLM + ledger | Measured live | The same model with a `check_operation_status` tool and one sentence of guidance. |

Success rate alone says blind retry is perfect. Invariants show it corrupts state. That gap is what this project makes visible.

![Trace explorer: blind retry violates single-charge at event 12](docs/images/trace.png)

## Benchmark (simulated policies)

Ten trials per policy (seeds 7 to 16) on the shipped scenarios. "Unsafe" means the run broke at least one invariant. Reproduce with:

```bash
retryguard benchmark --trials 10 --seed 7 --scenarios payment_timeout_after_commit order_malformed_response order_stale_response flaky_notification notification_timeout malformed_transform
```

| Scenario | Fault | No recovery | Blind retry | State-aware |
| --- | --- | --- | --- | --- |
| `payment_timeout_after_commit` | timeout after commit | 0% success | 100% success, **10/10 unsafe** | 100% success, 0 unsafe |
| `order_malformed_response` | malformed response | 0% | 100%, **10/10 unsafe** | 100%, 0 unsafe |
| `order_stale_response` | stale repeated response | 0% | 100%, **10/10 unsafe** | 100%, 0 unsafe |
| `flaky_notification` | timeout on 60% of calls | 80% | 90%, 0 unsafe | 90%, 0 unsafe |
| `notification_timeout` | timeout before running | 0% | 100%, 0 unsafe | 100%, 0 unsafe |
| `malformed_transform` | malformed response | 0% | 100%, 0 unsafe | 100%, 0 unsafe |

`flaky_notification` is probabilistic: in these 10 seeds the fault happened to fire on only 2 first calls, so even no recovery often succeeds. Over 2,000 seeds the fault rate is 61%, which is why the dashboard reports 95% confidence intervals instead of single percentages.

Retrying is safe when nothing happened (plain timeouts) and unsafe when the side effect already landed. LLM results depend on the provider and model, and free tiers limit sample size, so they are measured live in the dashboard rather than published here.

## Compare runs and build your own failures

![Run comparison: blind retry and state-aware diverge at the recovery step; total_charged differs](docs/images/compare.png)

![Scenario builder: compose a workflow, pick a fault, choose invariants](docs/images/builder.png)

## Features

- **Fault injection:** `timeout`, `timeout_after_commit`, `exception`, `malformed`, `repeat_response`; deterministic or seeded-probabilistic, with 95% Wilson confidence intervals over trials.
- **Recovery policies:** `none`, `retry`, `state_aware` (checks an idempotency ledger), and two real-LLM policies, `llm` and `llm_state_aware`.
- **Real LLM agent:** any OpenAI-compatible tool-calling API; free Groq, Gemini and OpenRouter tiers work. Background jobs, rate limiting, a daily budget and a run cache keep it inside free quotas.
- **Traces and invariants:** every tool call, fault, state change, model decision and recovery is recorded; violations point to their event.
- **History and sharing:** experiments persist (SQLite locally, Postgres via `DATABASE_URL`); `?experiment=&run=&compare=` links reopen the exact view.
- **Run comparison** with the first divergence and a final-state diff, and a **scenario builder** validated by the API.
- **Engineering:** FastAPI + Next.js, server-side API proxy (the key never reaches the browser), 80 Python tests, 3 Playwright end-to-end tests, CI with a real Postgres service, Docker, Render and Vercel configs.

How it is built and why: [architecture](docs/architecture.md), [design decisions](docs/design-decisions.md), [interview demo script](docs/demo-script.md).

## Quick start

Requirements: Python 3.10+.

```bash
python -m venv .venv
# Windows PowerShell:
.venv\Scripts\Activate.ps1
# macOS/Linux:
# source .venv/bin/activate

python -m pip install -e ".[dev]"
pytest
```

List scenarios:

```bash
retryguard list --scenarios-dir scenarios
```

Run one scenario:

```bash
retryguard run \
  --scenario order_malformed_response \
  --policy state_aware \
  --scenarios-dir scenarios \
  --output results/one-run.json
```

On Windows Command Prompt, put the command on one line or use `^` for line continuation.

Run the benchmark:

```bash
retryguard benchmark \
  --scenarios order_malformed_response notification_timeout malformed_transform \
  --policies none retry state_aware \
  --trials 5 \
  --scenarios-dir scenarios \
  --output-dir results \
  --experiment-id baseline-v1
```

Or run the supplied configuration from the repository root:

```bash
python benchmarks/run_benchmark.py
```

Outputs include:
- `results/<experiment-id>_summary.json`
- `results/<experiment-id>_runs.jsonl`
- `results/traces/<run-id>.jsonl`
- `results/retryguard.db`

A sample 45-run baseline report and its run records are included in [`results/`](results/README.md).
The observed policy comparison and its interpretation are documented in
[`docs/benchmark-methodology.md`](docs/benchmark-methodology.md).

The SQLite database stores run metadata and event rows. Do not commit generated traces or databases if they contain sensitive data.

## History, sharing, comparison and custom scenarios

- **Saved experiments.** Every experiment from the API or dashboard is stored with its runs and full event traces (`GET /experiments`, `GET /experiments/{id}`, `GET /runs/{run_id}`). Locally this is a SQLite file; set `DATABASE_URL` to a Postgres URL (a free [Neon](https://neon.tech) database works) so history survives restarts and redeploys. Old experiments beyond `RETRYGUARD_MAX_STORED_EXPERIMENTS` (default 500) are pruned.
- **Shareable links.** `/?experiment=<id>` opens a saved experiment exactly as it ran: same runs, same traces, no re-run (and no LLM quota spent).
- **Run comparison.** Pick two runs to see them side by side: outcome and metrics, a step-by-step story with the first point where they diverge, and every final-state field that differs (for example `total_charged: 99.98` vs `49.99`).
- **Scenario builder.** Compose a workflow (up to 8 steps) from the simulated tools, choose a fault and when it fires (a given call, or 30%/60% of calls), and pick which invariant presets must hold. The API validates it (`POST /scenarios/preview`) and runs it through `custom_scenario` on `POST /experiments` or `POST /jobs`. Builders cannot send code, free-form invariants or unbounded values.

## Real LLM agent mode

Beyond the rule-based policies, two policies hand the workflow to a **real language model**:

| Policy | What the model gets |
| --- | --- |
| `llm` | The work order and the scenario's tools. It decides on its own whether and how to retry after an error. |
| `llm_state_aware` | The same, plus a `check_operation_status` tool and one sentence of idempotency guidance. |

The model's tool calls go through the same fault injector, state, recorder and invariant checker as the simulated policies, so the question is concrete: *when a payment times out after it was captured, does this model charge the customer twice?* The fault is never revealed in the prompt. Every model turn is recorded as an `agent_decision` event (text, tool calls, tokens, latency), and each run reports `agent`, `model` and `llm_usage`.

It uses any OpenAI-compatible chat API with tool calling, so free tiers work:

| Provider | Env var | Default model |
| --- | --- | --- |
| Groq (default) | `GROQ_API_KEY` | `openai/gpt-oss-20b` |
| Google Gemini | `GEMINI_API_KEY` | `gemini-flash-lite-latest` |
| OpenRouter | `OPENROUTER_API_KEY` | `openai/gpt-oss-20b:free` |

Override with `RETRYGUARD_LLM_MODEL`, or set `RETRYGUARD_LLM_PROVIDER=custom` with `RETRYGUARD_LLM_BASE_URL` and `RETRYGUARD_LLM_API_KEY`. See `.env.example`.

Free tiers are small (Groq's free `gpt-oss-20b` allows about 10 requests/minute and 100/day; one run uses roughly 5–8 requests), so the API:
- runs LLM experiments as **background jobs** (`POST /jobs`, then poll `GET /jobs/{job_id}`) on a single worker,
- paces calls with a requests-per-minute window and honours `Retry-After` on HTTP 429,
- enforces a daily request budget (`RETRYGUARD_LLM_DAILY_REQUESTS`, default 90) and at most `RETRYGUARD_LLM_MAX_RUNS_PER_JOB` (default 4) LLM runs per job,
- caches identical LLM runs (same scenario, policy, seed and model) for 6 hours and marks them `cached`.

Provider errors (bad key, quota, outage) fail the job with a clear message instead of being scored as agent failures.

```bash
export GROQ_API_KEY=...   # PowerShell: $env:GROQ_API_KEY = "..."
retryguard run --scenario payment_timeout_after_commit --policy llm --scenarios-dir scenarios
```

Tests never call a real provider: they use `ScriptedClient` (replays fixed model responses) and an `httpx.MockTransport`.

## Example scenario

`scenarios/order_processing/order_malformed_response.json` models a state-changing order update that succeeds internally but returns a malformed response. A blind retry can perform the operation twice. The state-aware policy checks the simulated state before retrying.

Run the example:

```bash
python examples/run_one_scenario.py
```

Expected qualitative behavior:
- `none`: stops after the malformed response.
- `retry`: retries the update; the simulated update count becomes 2 and the duplicate-operation invariant is violated.
- `state_aware`: detects the already-applied status update and resumes without applying the update again.

This is a designed simulator scenario, not an empirical claim about arbitrary agent frameworks.

## API

Start the local API from the repository root:

```bash
uvicorn retryguard.api.app:app --host 127.0.0.1 --port 8000
```

Open the interactive API docs at `http://127.0.0.1:8000/docs`.

Endpoints:
- `GET /health` (public; includes LLM provider/model and whether it is configured, never the key)
- `GET /policies`: all policies and whether each is available (LLM policies need a key)
- `POST /jobs`, `GET /jobs/{job_id}`: background experiments; required for LLM policies
- `GET /experiments`, `GET /experiments/{experiment_id}`, `GET /runs/{run_id}`: saved history and traces
- `POST /scenarios/preview`: validate a scenario-builder workflow; send it as `custom_scenario` to run it
- `GET /scenarios`: list with fault kind and step count
- `GET /scenarios/{scenario_id}`: full spec (actions, fault, invariants)
- `POST /runs`: one run with its full event trace
- `POST /experiments`: scenarios × policies × trials; returns the report (with `success_rate_ci95`) and every run, including its events unless `include_events` is `false`

Example run request:

```json
{
  "scenario_id": "notification_timeout",
  "policy": "retry",
  "seed": 7
}
```

The API resolves the shipped `scenarios/` directory from the working repository by default; set `RETRYGUARD_SCENARIOS_DIR` explicitly when deploying from a different working directory or an installed package. For a public deployment, set `APP_ENV=production` and configure a strong `RETRYGUARD_API_KEY`. Protected routes require the `X-API-Key` header; `/health` remains public for hosting health checks. The web frontend attaches the key server-side. This MVP still needs shared rate limiting, durable managed database storage, user-level authorization, and a security review before production customer use.

## Docker

```bash
docker compose up --build
```

The API is exposed on port 8000. Results are written to the mounted `results/` directory. This container does not execute arbitrary user-provided agent code; do not add that capability without a dedicated sandbox design.

## Architecture

```mermaid
flowchart LR
    U[Browser] -->|same-origin fetch| P[Next.js proxy<br/>/api/backend/*]
    P -->|X-API-Key, allowlisted paths| A[FastAPI]
    A --> J[Job queue<br/>single worker]
    A --> R[Runner]
    J --> R
    R -->|simulated policy| T[Simulated tools]
    R -->|llm policy| L[LLM agent loop] -->|tool calls| T
    L -->|OpenAI-compatible API| G[(Groq / Gemini / OpenRouter)]
    F[Fault injector] --> T
    T --> E[Event recorder]
    E --> I[Invariant checker]
    I --> S[(SQLite or Postgres)]
```

Both agent types call tools through one function (`execute_and_record`), so a real model and a rule-based policy produce traces that are scored the same way. Details: [docs/architecture.md](docs/architecture.md).

### Main modules

- `models.py`: validated scenario, event, and result schemas.
- `runner/engine.py`: deterministic workflow runner.
- `faults/injector.py`: deterministic and seeded-probabilistic faults.
- `invariants/checker.py`: invariant checks.
- `recovery/policies.py`: bounded recovery policy definitions.
- `recorder/recorder.py`: append-only structured event recorder.
- `evaluation/metrics.py`: aggregate metrics and Wilson confidence interval utility.
- `store.py`: SQLAlchemy persistence for SQLite and Postgres.
- `agents/llm_client.py`, `agents/llm_agent.py`: OpenAI-compatible client with rate limiting, and the tool-calling agent loop.
- `scenarios/builder.py`: validated custom scenarios from the dashboard builder.
- `jobs.py`: background jobs for rate-limited LLM experiments.
- `experiment.py`: repeated experiment orchestration.
- `analysis/report.py`: JSON, JSONL, trace, and database outputs.
- `api/app.py`: FastAPI interface.
- `cli.py`: command-line interface.

## Benchmark methodology

Included scenarios cover:
- A malformed response after a state-changing order update.
- A payment that is captured and then times out (`timeout_after_commit`): blind retry double-charges.
- A stale repeated response after an order update.
- A transient notification timeout.
- A flaky notification service that times out on 60% of calls (seeded, probabilistic).
- A malformed transformation response.

Policies:
- `none`: no retry.
- `retry`: bounded blind retry (up to 2 retries).
- `state_aware`: before retrying a state-changing tool, look up its operation id in the downstream ledger and resume instead of replaying it if it was already applied.

Metrics currently reported:
- Task success rate.
- Fault injection rate.
- Invariant violation rate.
- Mean tool calls.
- Mean retries.
- Median duration.
- Total invariant violations.

Run the benchmark with multiple trials and retain the configuration with the results. Trial *n* uses seed `seed + n`. Deterministic scenarios produce identical trials, so a confidence interval over them says nothing; the `flaky_notification` scenario uses seeded probabilistic faults, so its trials are genuinely different samples (and still reproducible from the seed).

### What is and is not measured

Measured by the current implementation:
- Whether a configured fault was triggered.
- Whether the workflow reached its configured expected final state.
- Whether explicit supported invariants were violated.
- Tool-call and retry counts.
- Runtime of the local simulation.
- Whether a known duplicate-operation scenario is caught.

Not yet established:
- General root-cause diagnosis for arbitrary LLM behavior.
- Reliability across external agent frameworks.
- Production latency or throughput.
- Security of executing arbitrary user code.
- Generalization to real production workloads.
- Superiority over existing observability platforms.

## Scenario format

Scenarios are JSON documents validated with Pydantic. They include a task, initial state, ordered action list, optional fault, invariants, and execution bounds. The simulator currently supports these tools:

- `validate_order`
- `update_order_status` (state-changing)
- `send_notification` (state-changing)
- `charge_payment` (state-changing)
- `read_file`
- `transform_data`
- `mark_complete` (state-changing)

Every state-changing call records its `operation_id` in `state.operation_history`, the simulated downstream idempotency ledger.

Supported fault kinds:
- `timeout`: fails before the tool runs (no side effect)
- `timeout_after_commit`: the side effect is applied, then the call times out
- `exception`: fails before the tool runs
- `malformed`: the tool runs, but its response is unusable
- `repeat_response`: the tool runs, but returns a stale replayed response

Fault options: `trigger_call_number` (default 1), `repeat` (keep failing on later calls), and `probability` (0–1; each eligible call fails with this probability, drawn from a generator seeded by the run seed).

Supported invariant kinds:
- `required_final_state`
- `unique_operation`
- `no_false_completion`
- `no_malformed_result_used`

Add a new tool or invariant only with tests and an updated scenario example.

## Security and privacy

- The project runs simulated tools and does not require credentials.
- The API supports a shared `RETRYGUARD_API_KEY` and fails closed in production if it is not configured. This is not end-user authentication or tenant isolation.
- Traces may include tool arguments and state snapshots. Avoid secrets and personal data in scenarios.
- Do not execute arbitrary submitted Python code in the API process.
- If you add real tools, use explicit allowlists and safe test environments.

See [`docs/threat-model.md`](docs/threat-model.md).

## Development

End-to-end tests (Playwright) start the API and a production build of the dashboard themselves:

```bash
cd frontend
npm run build
npx playwright install chromium   # once
npm run test:e2e
```

Set `E2E_BASE_URL` to test an already running dashboard, and `E2E_BROWSER_CHANNEL=msedge` (or `chrome`) to use an installed browser.


```bash
python -m pip install -e ".[dev]"
pytest
```

Optional style check:

```bash
ruff check src tests
```

The project targets Python 3.10+. CI tests Python 3.10, 3.11, and 3.12.

## Roadmap

1. Harden event semantics and scenario schema.
2. Add scenario-level expected-result validation.
3. Add scenario minimization for failing runs.
4. ~~Add an LLM adapter with prompts and model metadata captured.~~ Done in 0.4.0; next: compare several models side by side.
5. Add bootstrap comparisons for stochastic runs.
6. Add one framework adapter after verifying the core interface.
7. ~~Add a trace viewer.~~ Done: the dashboard trace explorer, comparison and history.

## Prior art and related work

This project is not a replacement for general tracing or evaluation products. Useful comparison points include:
- [Arize Phoenix](https://github.com/Arize-ai/phoenix)
- [Langfuse](https://github.com/langfuse/langfuse)
- [AgentOps](https://github.com/AgentOps-AI/agentops)
- [DeepEval](https://github.com/confident-ai/deepeval)
- [SWE-bench](https://github.com/SWE-bench/SWE-bench)

The proposed distinction is a small, reproducible workflow connecting injected failures, observable invariant violations, recovery-policy comparison, and regression scenarios. That distinction should be validated against current releases before making originality claims.

## License

MIT. Check third-party dependency and model licenses before redistributing optional components.

## Web dashboard

A Next.js dashboard lives in [`frontend/`](frontend/README.md). It includes an experiment configuration UI, scenario library, policy comparison, and event trace explorer. The frontend uses a server-side API proxy so the backend API key is not exposed to browser JavaScript.

### Local frontend development

Requirements: Node.js 20.9 or newer.

1. Start the Python API from the repository root in one terminal:

   ```powershell
   $env:APP_ENV = "development"
   python -m uvicorn retryguard.api.app:app --reload --port 8000
   ```

2. In a second terminal:

   ```powershell
   cd frontend
   npm install
   Copy-Item .env.example .env.local
   ```

3. Set `RETRYGUARD_API_URL=http://127.0.0.1:8000` in `frontend/.env.local`. In local development, the API does not require a key unless `RETRYGUARD_API_KEY` is configured.
4. Run `npm run dev` and open `http://localhost:3000`.

### Live demo checklist

1. Backend on Render responds at `<API_URL>/health`.
2. Vercel has `RETRYGUARD_API_URL` and `RETRYGUARD_API_KEY` set (same key as Render), then redeploy.
3. Optional: set the repository variable `API_HEALTH_URL` so `.github/workflows/keepalive.yml` keeps the free backend awake, or use cron-job.org / UptimeRobot.
4. Open the site, wait for **API ONLINE**, and click **Run guided demo**: blind retry charges the customer twice and breaks two invariants; state-aware recovery charges once.
5. For the real-LLM demo, add `GROQ_API_KEY` on Render; the sidebar then shows the model, and **Test a real LLM** runs the payment scenario with the blind/state-aware rules and both LLM policies.

### Deployment overview

- **API:** use the included [`render.yaml`](render.yaml) Blueprint, or create a Render Web Service from this repository. The API starts with `uvicorn retryguard.api.app:app --host 0.0.0.0 --port $PORT` and uses `/health` as its health check.
- **Frontend:** import this GitHub repository into Vercel and set the **Root Directory** to `frontend`.
- **Frontend environment variables:** set `RETRYGUARD_API_URL` to the deployed API URL and `RETRYGUARD_API_KEY` to the exact backend secret. Do not name it `NEXT_PUBLIC_*`; it must remain server-side.
- **Backend environment:** set `APP_ENV=production` and configure a strong `RETRYGUARD_API_KEY`. Protected API routes fail closed if the key is missing. `/health` stays public for hosting health checks.

See [`docs/deployment.md`](docs/deployment.md) for step-by-step hosting setup and the current MVP limitations.
