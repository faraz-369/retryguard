# Changelog

## 0.6.0: Interview-ready polish

- Project renamed from AgentFault Lab to **RetryGuard** (package `retryguard`, CLI `retryguard`, env vars `RETRYGUARD_*`). Probabilistic fault draws changed with the seed prefix.
- README rewritten around the double-charge story: screenshots, a measured benchmark table (10 trials per policy), an architecture diagram, and links to new docs.
- New `docs/architecture.md` (system and run sequence diagrams, free-tier constraints), `docs/design-decisions.md` (12 decisions with trade-offs) and `docs/demo-script.md` (5-minute interview walkthrough and likely questions).
- Dashboard: "How it works" strip; share links now keep the open run and comparison (`&run=&compare=`).
- Accessibility: every text colour meets WCAG AA contrast (4.5:1), minimum text size raised from 8px to 10px, skip link, keyboard-operable trace rows, reduced-motion support.
- OpenGraph and Twitter preview image and metadata for shared links.
- Proxy rate limit split into reads (240/min) and writes (30/min); a few page views could previously hit the old shared 30/min limit.
- API logs one JSON line per request with an `X-Request-ID`; bodies and keys are never logged.
- Playwright end-to-end tests (guided demo, comparison, share link, builder, keyboard) run in CI.
- Dev-dependency advisories in the ESLint toolchain resolved with `npm audit fix` (0 vulnerabilities).


## 0.5.0: History, sharing, comparison, scenario builder

- Experiments, runs and traces are stored through SQLAlchemy: SQLite locally, Postgres (for example free Neon) when `DATABASE_URL` is set. Oldest experiments are pruned past `RETRYGUARD_MAX_STORED_EXPERIMENTS`.
- New endpoints: `GET /experiments`, `GET /experiments/{id}`, `GET /runs/{id}`, `POST /scenarios/preview`; `custom_scenario` on `POST /experiments` and `POST /jobs`; `/health` reports the storage backend.
- Dashboard: history panel, shareable `?experiment=` links that reopen the saved result, side-by-side run comparison with divergence and final-state diff, and a scenario builder with API-validated previews.
- Cached LLM runs now get their own run id, so one run is never shared between two saved experiments.
- Probabilistic faults seed their generator from a string, so consecutive seeds give independent draws (seeds 7 to 13 previously all drew below 0.6 on the first call). Probabilistic results differ from 0.4.0 for the same seed.
- CI runs the store tests against a real Postgres 16 service.

## 0.4.0: Real LLM agent mode

- New policies `llm` and `llm_state_aware`: a real model runs the workflow through the same fault injector and invariant checker. `llm_state_aware` also gets a `check_operation_status` ledger tool.
- One OpenAI-compatible client for Groq (default `openai/gpt-oss-20b`), Gemini and OpenRouter free tiers, with an RPM window, daily budget, `Retry-After` handling and clear provider errors.
- Background jobs (`POST /jobs`, `GET /jobs/{id}`) so rate-limited LLM experiments do not hit request timeouts; `GET /policies`; LLM status on `/health`.
- 6-hour cache for identical LLM runs to protect free quotas; runs report `agent`, `model`, `llm_usage` and `cached`.
- Every model turn is recorded as an `agent_decision` trace event.
- Dashboard: LLM policies (disabled with a hint when no key is set), **Test a real LLM** button, job progress, model text in the trace, model and token summary.
- Engine refactor: one shared `execute_and_record` and `finalize_run` for simulated and LLM agents.
- 21 new tests using a scripted model and a mocked HTTP provider; no test calls a real API.


## 0.3.0: Reliable live demo and recovery fixes

Fixes
- `repeat_response` faults were injected but silently accepted; stale responses are now rejected and recorded.
- `repeat: true` only applied to pre-execution faults; malformed and stale-response faults now repeat too.
- The run `seed` had no effect. Faults can now be probabilistic (`probability`), seeded per trial, so trials differ and stay reproducible.
- State-aware recovery was hardcoded to `update_order_status`; it now checks a generic idempotency ledger for every state-changing tool.
- The trace explorer showed a separate extra run instead of the experiment's runs; experiments now return every run's events.
- Removed unused imports flagged by ruff; ruff now runs in CI.

Added
- `timeout_after_commit` fault kind and `charge_payment` tool.
- Scenarios: `payment_timeout_after_commit`, `order_stale_response`, `flaky_notification`.
- `GET /scenarios/{id}`, `GET /`, `success_rate_ci95` per policy, `seed` and `fault_injections` on each run, invariant-violation events in traces, CLI `--seed`.
- Dashboard: real API status with cold-start handling, guided demo, scenario blueprint, clickable run picker, expandable events, violation callouts, final-state view, configurable seed.
- Proxy waits up to 55 s for a sleeping free-tier backend; the API key is optional in local development.
- `keepalive.yml` workflow to keep a free Render backend warm.
- Upgraded Next.js to ^16.5.1 (16.0.0–16.4.4 had moderate advisories, including one affecting routes that forward fetched responses).

Required after deploying
- Set `RETRYGUARD_API_URL` and `RETRYGUARD_API_KEY` in Vercel and redeploy; the live site showed "API is not configured" before this release.

Removed
- Decorative UI that did nothing (workspace picker, user card, notifications bell, sparkline, hardcoded "ENGINE ONLINE").


## 0.2.0 — Web dashboard MVP

- Added a responsive Next.js dashboard with experiment configuration, scenario library, policy comparison, and execution trace inspection.
- Added a server-side frontend proxy so the shared backend API key is not sent to browser JavaScript.
- Added a production fail-closed API-key guard for protected FastAPI endpoints and bounded experiment inputs.
- Added Render Blueprint deployment configuration and Vercel deployment documentation.
- Extended CI to test the Python backend and build/lint the frontend.
- Documented remaining production work: durable database, user-level authentication, shared rate limiting, monitoring, and security review.

## 0.1.0 — Initial research prototype

- Deterministic fault-injection simulator and structured execution traces.
- Three bounded recovery policies and explicit invariant checks.
- Repeated experiment runner with JSON, JSONL, and SQLite outputs.
- FastAPI service, CLI, sample scenarios, tests, Docker packaging, and CI workflow.
