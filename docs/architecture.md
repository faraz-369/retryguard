# Architecture

## Goals

- Free to run end to end: free hosting, free database, free LLM tiers.
- Faults are reproducible: deterministic, or seeded so every trial can be replayed.
- Rule-based policies and real LLMs are scored by the same code.
- Invariants are explicit contracts, not an LLM judge.
- The browser never holds a secret.

## System overview

```mermaid
flowchart LR
    subgraph Vercel
      UI[Next.js dashboard] --> PX[Route handler proxy<br/>/api/backend/...]
    end
    subgraph Render
      API[FastAPI] --> JOBS[JobManager<br/>1 worker thread]
      API --> RUN[run_scenario]
      JOBS --> RUN
      RUN --> SIM[Simulated policy loop]
      RUN --> LLM[LLM agent loop]
      SIM --> EXE[execute_and_record]
      LLM --> EXE
      EXE --> TOOLS[Simulated tools + state]
      FI[FaultInjector] --> EXE
      EXE --> REC[EventRecorder]
      REC --> INV[Invariant checker]
      INV --> STORE[RunStore]
    end
    PX -->|X-API-Key| API
    LLM -->|chat/completions + tools| PROV[(Groq / Gemini / OpenRouter)]
    STORE --> DB[(Neon Postgres or SQLite)]
```

## One run, step by step

```mermaid
sequenceDiagram
    participant A as Agent (policy or LLM)
    participant X as execute_and_record
    participant F as FaultInjector
    participant T as Tools/state
    participant R as Recorder
    A->>X: charge_payment(order-1, 49.99, op=charge-order-1)
    X->>F: before_call
    X->>T: apply charge (state + ledger)
    X->>R: STATE_CHANGED
    F-->>X: timeout_after_commit
    X->>R: FAULT_INJECTED, TOOL_ERROR
    X-->>A: error message only
    alt blind retry
      A->>X: charge_payment again
      X->>R: STATE_CHANGED (same op id) → single-charge violated
    else state-aware / LLM + ledger
      A->>X: check_operation_status(charge-order-1)
      X-->>A: applied: true → continue
    end
```

1. A `ScenarioSpec` (shipped JSON or built in the dashboard) gives the workflow, the fault and the invariants.
2. The runner creates a fresh state copy, a recorder and a `FaultInjector` seeded from the run seed.
3. The agent acts. Simulated policies walk the ordered actions; the LLM agent gets a work order and tool schemas and decides each call itself. The fault is never described to the model.
4. Every call goes through `execute_and_record`, which applies the side effect, records `STATE_CHANGED` even if the call then fails, and appends state-changing operation ids to a ledger.
5. After the run, invariants are checked against the trace and final state. Each violation is written into the trace at the event that caused it.
6. `finalize_run` builds one `RunResult` for both agent types; the experiment runner stores it.

## Why the LLM path is fair

- Same tools, same injector, same invariant checker as the rule-based policies.
- The model only sees what a real agent would: the task, tool results and error strings.
- `llm` and `llm_state_aware` differ only by the ledger tool and one sentence of guidance, so the comparison isolates that capability.
- Provider failures (bad key, quota, outage) raise and fail the job; they are never scored as agent failures.

## Free-tier constraints and how the design absorbs them

| Constraint | Design response |
| --- | --- |
| Render free tier sleeps; ~50 s cold start | Health poller in the UI shows "waking up"; optional keep-alive workflow. |
| Vercel functions time out | LLM experiments run as background jobs (`POST /jobs`, poll `GET /jobs/{id}`). |
| Groq free tier: ~10 requests/min, ~100/day | Sliding-window rate limiter, `Retry-After` on 429, daily budget, max LLM runs per job, 6-hour run cache. |
| Render disk is wiped on deploy | `DATABASE_URL` switches storage to Postgres (free Neon). |
| Free databases are small | Oldest experiments are pruned past `RETRYGUARD_MAX_STORED_EXPERIMENTS`. |

## Storage

`store.py` uses SQLAlchemy Core with one schema for SQLite and Postgres:

- `rg_experiments`: config, counts, report JSON, and the builder spec for custom scenarios.
- `rg_runs`: one row per run with summary columns and the result JSON (without events).
- `rg_events`: the trace, one row per event, indexed by run and sequence.

History lists read only `rg_experiments`; a trace is fetched only when a run is opened. JSON, JSONL and trace files are still written to the results directory for offline inspection.

## Security boundaries

- The proxy forwards only allowlisted paths (`health`, `scenarios`, `policies`, `runs`, `experiments`, `jobs`, and ids matching strict patterns) and attaches the API key server-side.
- The API fails closed in production without `RETRYGUARD_API_KEY`.
- Custom scenarios are built from enums and bounded fields; there is no code execution and no free-form invariant.
- Requests are logged as one JSON line each with a request id; payloads and keys are never logged.

See [threat-model.md](threat-model.md) and [limitations.md](limitations.md).
