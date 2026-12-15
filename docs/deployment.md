# Deployment guide

This guide deploys the current RetryGuard **simulator MVP**. It is not a claim that the project is already a fully production-hardened multi-tenant SaaS.

## Before deploying

- Push the code to GitHub.
- The backend uses a shared API key for protected endpoints. The Next.js server-side proxy attaches that key; browser code never receives it.
- Do not expose `/scenarios`, `/runs`, or `/experiments` publicly without setting `APP_ENV=production` and a strong `RETRYGUARD_API_KEY`.
- The included simulator only runs the repository's shipped scenarios. It does not execute arbitrary user code.

## 1. Deploy the API on Render

1. Sign in to [Render](https://render.com/).
2. Choose **New → Blueprint** and connect `faraz-369/retryguard`, or create a Web Service from that repository.
3. Choose branch `main`.
4. If using the Blueprint, review `render.yaml` and create the service named `retryguard-api`.
5. Confirm the environment variables:
   - `APP_ENV=production`
   - `RETRYGUARD_API_KEY`: a strong random secret. The Blueprint generates one.
   - `RETRYGUARD_RESULTS_DIR=/tmp/retryguard-results`
   - `GROQ_API_KEY` (optional): a free key from https://console.groq.com/keys enables the real LLM policies.
   - `DATABASE_URL` (optional, recommended): keeps experiment history across redeploys. See below.
6. Wait for deployment to complete. Copy the service URL, such as `https://retryguard-api.onrender.com`.
7. Open `<API_URL>/health`. It should return JSON with `"status":"ok"`.

The API intentionally returns `503` for protected endpoints if `APP_ENV=production` but `RETRYGUARD_API_KEY` is missing. A `401` from `/scenarios` without the key is expected after the key is configured.

### Free persistent history with Neon Postgres

Render's free disk is wiped on every deploy, so without a database the History panel starts empty after each release.

1. Create a free project at [neon.tech](https://neon.tech) and copy the connection string from **Connect**. It looks like `postgresql://user:password@ep-xxx.region.aws.neon.tech/neondb?sslmode=require`.
2. In Render, add it as the `DATABASE_URL` environment variable and redeploy. Tables are created on first start.
3. Open `<API_URL>/health`: `storage.backend` should be `postgres`, and the dashboard's History panel shows a **POSTGRES** badge.

Neon's free tier suspends idle databases; the first request after a pause takes a second or two longer. Supabase or any other Postgres works the same way.

## 2. Deploy the frontend on Vercel

1. Sign in to [Vercel](https://vercel.com/).
2. Choose **Add New → Project**, then import `faraz-369/retryguard`.
3. Set **Root Directory** to `frontend`.
4. Let Vercel detect Next.js. The build command should be `npm run build` (or the detected equivalent).
5. Add these environment variables for Preview and Production as appropriate:
   - `RETRYGUARD_API_URL`: the Render API URL, without a trailing slash.
   - `RETRYGUARD_API_KEY`: the exact same secret as the Render service.
6. Deploy and open the generated Vercel URL.
7. Check that the scenario list loads, run a scenario, inspect the trace, and export a trace JSON file.

Never prefix `RETRYGUARD_API_KEY` with `NEXT_PUBLIC_`. `NEXT_PUBLIC_` variables are embedded in client-side JavaScript.

## 3. Keep the free backend awake (optional, recommended for demos)

Render free services sleep after about 15 minutes idle. The dashboard handles this: it shows **API WAKING UP** and the proxy waits up to 55 seconds. For an instant first load during interviews:

- Set the GitHub repository variable `API_HEALTH_URL` to `<API_URL>/health`; `.github/workflows/keepalive.yml` then pings it every 10 minutes. GitHub may delay scheduled runs and pauses them after 60 days without repository activity.
- Or create a free monitor at cron-job.org or UptimeRobot that calls `<API_URL>/health` every 10 minutes.

One always-on free service uses about 744 of Render's 750 free instance hours per month, so keep only one free service awake.

## 4. Git workflow

The current deployment configuration targets the published `main` branch. For future changes, work on a separate branch, verify tests and the frontend build, then open a pull request into `main`. Merge only after reviewing the changes.

## Current limitations before calling this production SaaS

- The current run store is SQLite-based and the included Render configuration writes outputs to `/tmp`, which is ephemeral. Run history can be lost when the service restarts or redeploys. Use a managed persistent database before promising durable history.
- There is no user identity, workspace isolation, billing, or per-user quota system.
- The API key is a single shared service secret, not end-user authentication.
- The included simulator is deterministic and narrow; benchmark results only describe included scenarios.
- Free hosting plans can sleep or have resource limits. Review current provider pricing and limits before relying on this for important workloads.

For a public demo, this deployment pattern protects the API secret and demonstrates the current features. Before production customer use, add managed PostgreSQL persistence, user authentication/authorization, per-user quotas, monitoring, backups, and security review.
