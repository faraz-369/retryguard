# Limitations

1. Simulated policies run a deterministic simulator. The LLM policies run a real model, but against simulated tools and a single OpenAI-compatible adapter, not arbitrary agent frameworks.
2. Failure localization is limited to observable invariant violations.
3. The included scenarios are hand-authored and small.
4. Local duration measurements are not production performance measurements.
5. LLM results depend on the provider, model and its version, and free-tier quotas (~100 requests/day on Groq) keep sample sizes small. A handful of LLM runs is an illustration, not a benchmark.
6. Recovery policies are intentionally simple.
7. The backend uses a shared API key for the hosted demo, not end-user authentication or workspace isolation.
8. The frontend's in-memory rate limiter is best-effort only and is not a distributed rate-limiting system.
9. Without `DATABASE_URL`, history is a SQLite file in the results directory, which free hosts wipe on redeploy. With a Postgres URL it persists, but anyone with the dashboard can see every saved experiment: there are no user accounts or private workspaces.
10. The system does not execute arbitrary user code.
11. The project does not claim superiority over Phoenix, Langfuse, AgentOps, or other existing tools.
12. A successful test suite demonstrates behavior on the included scenarios only.
13. Background jobs and the LLM run cache live in memory on one instance; they are lost on restart and do not scale across instances.
14. The LLM sees the work order and tool results only; the fault is never described to it in advance. Prompts are in `src/retryguard/agents/llm_agent.py` and recorded per run.
