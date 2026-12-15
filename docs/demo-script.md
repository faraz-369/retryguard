# Interview demo script (5 minutes)

## Before the interview

1. Open `<API_URL>/health` about 2 minutes early so the free Render instance is awake. Check `llm.configured` and `storage.backend`.
2. Open the dashboard and run **Test a real LLM** once. The result is cached for 6 hours and saved in History, so the live demo does not depend on the LLM quota.
3. Keep that experiment's share link (with `&compare=`) ready as a fallback if the network is slow.

## 0:00 – The problem (30 s)

> "Agents call tools that have side effects. When a call fails, the agent has to decide whether to retry. If a payment was captured and only the response was lost, a retry charges the customer twice, and most dashboards still report that as a success."

## 0:30 – Guided demo (60 s)

Click **Run guided demo**.

- Point at the policy comparison: blind retry shows **100% success** and **2 violations**.
- Open the Blind retry run: "Violated single-charge at event #012" and "charged-exact-amount".
- "Success rate says blind retry is the best policy. Invariants say it is the only one that corrupted data."

## 1:30 – Compare (45 s)

Pick **Compare this run with → State-aware**.

- "They are identical until line 5: blind retry retries, state-aware checks the ledger and resumes."
- Final-state diff: `total_charged 99.98` vs `49.99`.

## 2:15 – Real LLM (75 s)

Open the saved LLM experiment from History (or click **Test a real LLM** if time allows).

- "The model gets the same tools and only the error message. It is never told what fault to expect."
- Open an LLM run: show the `agent_decision` rows with the model's own words and tool calls.
- Compare `llm` with `llm_state_aware`: "The only difference is one tool and one sentence. That isolates whether the model uses state before retrying."
- Report what the live run actually shows. If the naive model also charged once, say so: that is a finding too.

## 3:30 – Build a failure (45 s)

In **Scenario builder** (it opens with a checkout template): change the fault to **Stale repeated response** on *Charge payment*, click **Validate** to show the API-checked preview, then **Run**. Blind retry charges twice again; state-aware does not.

- "Visitors can compose scenarios, but only from bounded, validated parts: no code execution."

## 4:15 – Engineering (45 s)

- Next.js proxy keeps every key server-side; the API fails closed without its key.
- Free-tier design: background jobs, rate limiter, daily budget and cache for a 100-requests/day LLM tier; Postgres on Neon because the Render disk resets.
- 80 backend tests, 3 Playwright end-to-end tests, CI against real Postgres.

## Likely questions

**Why not use an LLM as the judge?** Invariants are deterministic, free and point to an exact event. A judge adds cost and its own error rate.

**How would this work with a real agent framework?** Wrap the framework's tool executor with `execute_and_record`; the recorder, injector and invariants stay the same. That adapter is on the roadmap.

**Isn't 10 trials too few?** For deterministic faults one trial is exact. For probabilistic ones the dashboard shows a Wilson 95% interval so the uncertainty is visible; LLM sample sizes are limited by the free tier, and the README says so.

**What was hardest?** Keeping the LLM comparison fair: same execution path, no hints in the prompt, provider errors separated from agent errors, and caching that stays honest (cached runs are labelled).

**A bug you found?** The probabilistic fault RNG: integer seeds 7–13 all drew below 0.6 first, so a 60% fault fired in 7 of 7 trials. Seeding from a string fixed the correlation.

**What would you add next?** Multi-model comparison on the same scenario, a LangGraph adapter, and user workspaces.
