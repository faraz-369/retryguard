# Design decisions

Each decision lists the choice, why, and what it costs. These double as talking points.

## 1. Invariants over success rate

**Choice:** score runs with explicit contracts (`unique_operation`, `required_final_state`, `no_false_completion`, `no_malformed_result_used`) as well as task success.
**Why:** blind retry reaches 100% success on the payment scenario while charging twice. A success metric alone would rank the most dangerous policy first.
**Cost:** invariants must be written per workflow and only catch what they describe.

## 2. Record the side effect even when the call fails

**Choice:** `STATE_CHANGED` is recorded before a `timeout_after_commit` error is raised.
**Why:** that is what happens in real systems: the payment provider captured the money, then the network dropped. Without this, the duplicate would be invisible in the trace.

## 3. One execution path for rules and models

**Choice:** both the rule-based loop and the LLM loop call `execute_and_record` and `finalize_run`.
**Why:** if the LLM had its own tool plumbing, any difference in results could be an artefact of plumbing. Sharing it makes the comparison a property of the decision maker only.

## 4. The model is never told about the fault

**Choice:** the prompt contains the work order and tools; faults appear only as tool error strings.
**Why:** telling the model "this call may time out after committing" turns the test into reading comprehension. The `llm_state_aware` variant adds one tool and one sentence, so the measured difference is that capability.

## 5. Idempotency ledger as the recovery primitive

**Choice:** state-changing tools append an operation id to a ledger that a state-aware agent can query.
**Why:** this mirrors idempotency keys in payment APIs and outbox tables in services: the standard way to make retries safe is to ask "did this already happen?" before repeating it.

## 6. Seeded randomness, decorrelated

**Choice:** probabilistic faults draw from `random.Random(f"retryguard:{seed}:{fault_id}")`; trial n uses seed + n.
**Why:** every trial is reproducible from its seed. Integer seeds 7–13 in Mersenne Twister all produced a first draw below 0.6, which made a "60%" fault fire in 7 of 7 trials; string seeding removes that correlation. Found while testing the scenario builder.

## 7. Background jobs for LLM experiments

**Choice:** LLM experiments are queued (`POST /jobs`) and polled, on a single worker.
**Why:** free tiers allow about 10 requests a minute and a run takes 5–8 requests, so a 4-run job can take a minute or more, longer than a serverless request may live. One worker keeps the whole process inside the provider's rate limit.
**Cost:** jobs live in memory and are lost on restart.

## 8. Cache identical LLM runs

**Choice:** same scenario, policy, seed and model within 6 hours replays the recorded run, marked `cached`, with a new run id.
**Why:** a demo is usually run several times in an hour; the daily quota should not decide whether it works. Marking it keeps the result honest.

## 9. One schema, two databases

**Choice:** SQLAlchemy Core; SQLite by default, Postgres when `DATABASE_URL` is set.
**Why:** zero setup locally, and persistence on free hosting where the disk is wiped on deploy. CI runs the store tests against Postgres 16 so the second backend is not just assumed.

## 10. Shareable state lives in the URL

**Choice:** `?experiment=&run=&compare=` reopens the saved view.
**Why:** a link in a message or a CV should show the exact result, without re-running anything or spending LLM quota.

## 11. A builder, not a code box

**Choice:** custom scenarios are composed from five tools, five fault kinds and four invariant presets, all bounded and validated by the API.
**Why:** it lets a visitor ask "what if the status update returned stale data?" without the project running arbitrary code.

## 12. Secrets stay server-side

**Choice:** the browser talks only to a Next.js route handler that allowlists paths and adds `X-API-Key`; LLM keys exist only on the API server.
**Why:** a public demo with a key in client JavaScript is a key published to everyone.

## Things deliberately left out

- User accounts and private workspaces: every visitor sees the same history.
- Adapters for agent frameworks (LangGraph, CrewAI): the core interface should settle first.
- An LLM judge: deterministic invariants are cheaper, reproducible and explainable.
