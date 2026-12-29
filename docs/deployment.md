# Deploying ApprendreAI to Railway

The goal is a public site anyone can open. The result:

```text
https://<frontend>.up.railway.app   Next.js   (Railway service "frontend", root /frontend)
https://<backend>.up.railway.app    FastAPI   (Railway service "backend",  root /backend)
private network only                PostgreSQL (Railway database "Postgres")
```

It's the same three containers as `docker-compose.yml`, each built from its existing Dockerfile. No code changes are needed per environment, only variables.

Dashboard labels below match Railway's docs as of December 2026. If a button has moved, search Railway's docs for the setting name.

## 0. Before you start: protect your OpenAI bill

Anyone with the link can use the site, so set three layers of protection:

1. **OpenAI budget limit (the real safety net).** In the OpenAI dashboard, create a separate *project* for this demo, create an API key inside it, and set a monthly budget limit on that project (e.g. $10). If the key ever leaks, you revoke that one key and nothing else breaks.
2. **Daily cap in the app.** `DAILY_ANALYSIS_LIMIT` (default 300 runs per UTC day, all visitors combined). After that, the site politely says to try tomorrow.
3. **Per-visitor rate limit.** `RATE_LIMIT_PER_MINUTE` (default 10 per IP).

After your first few real analyses, check the cost per request in OpenAI's usage page. Multiply by `DAILY_ANALYSIS_LIMIT` to get your worst-case daily spend, and adjust the limit if needed.

## 1. Create the project

1. Make sure the latest code is pushed to `main` on GitHub (`efei01/ApprendreAI`).
2. Sign in to [railway.com](https://railway.com) with GitHub. Pick a plan: **Hobby** ($5/month, which includes $5 of usage) is the sensible choice. The Free plan is aimed at apps that sleep when idle, so the first visit after a quiet period can be slow or fail. (Prices from Railway's docs, December 2026.)
3. **New Project → Deploy from GitHub repo →** `efei01/ApprendreAI`. Allow Railway's GitHub app to access the repo when asked. This creates the first service, which will become the backend.

## 2. Add PostgreSQL

In the project: **+ New → Database → PostgreSQL**. Keep the service name **`Postgres`**; the backend's variables refer to it by that name. Don't enable public access: only the backend needs the database, and it reaches it over Railway's private network.

## 3. Configure the backend service

Open the service created in step 1 (rename it **`backend`** in its Settings).

**Settings → Source → Root Directory:** `/backend`. Railway finds `backend/Dockerfile` and builds it.

**Variables** (Variables tab):

| Variable | Value |
|---|---|
| `OPENAI_API_KEY` | the demo project's key from step 0 |
| `OPENAI_MODEL` | e.g. `gpt-5-mini` |
| `DATABASE_URL` | `${{Postgres.DATABASE_URL}}` (a reference; Railway fills in the private URL) |
| `PORT` | `8000` (must match the domain's target port below) |
| `BACKEND_CORS_ORIGINS` | leave for now, set in step 5 |
| `RATE_LIMIT_PER_MINUTE` | optional, default `10` |
| `DAILY_ANALYSIS_LIMIT` | optional, default `300` |
| `OPENAI_INPUT_PRICE_PER_1M_TOKENS`, `OPENAI_OUTPUT_PRICE_PER_1M_TOKENS` | optional, enables `estimated_cost` |

Railway's Postgres URL starts with `postgres://` or `postgresql://` and has no driver suffix. `app/db/url.py` adds `+psycopg` automatically, so paste the reference exactly as shown.

**Settings → Networking → Generate Domain.** Enter **`8000`** as the target port. Railway gives a URL like `https://backend-production-xxxx.up.railway.app`. Copy it.

The target port is where Railway sends traffic inside the container, so it must be the port the app listens on. `backend/start.sh` listens on `PORT`. If you don't set `PORT`, Railway injects its own value, which may not be 8000. Setting it yourself keeps the two in step.

**Settings → Deploy:**
- **Healthcheck Path:** `/health`. Railway won't switch traffic to a new deployment until this returns 200, and it keeps checking afterwards.
- Keep **1 replica**. The per-IP rate limiter lives in the process's memory, so several replicas would each count separately.
- Leave **Serverless** (app sleeping) off.

Migrations run automatically: `start.sh` runs `alembic upgrade head` before starting the server, exactly as in Docker Compose.

Check it works: open `https://<backend-domain>/health`. You should see `{"status":"ok","database":"ok"}`.

## 4. Add the frontend service

1. **+ New → GitHub Repo →** `efei01/ApprendreAI` again. Rename the new service **`frontend`**.
2. **Settings → Source → Root Directory:** `/frontend`.
3. **Variables:**
   - `PORT` = `3000` (must match the target port in the next step)
   - `NEXT_PUBLIC_API_BASE_URL` = `https://<backend-domain>` (https, **no trailing slash**)

   The API URL is baked into the JavaScript at **build** time. Railway passes it to the build because `frontend/Dockerfile` declares `ARG NEXT_PUBLIC_API_BASE_URL`. If you change it later, the frontend has to be rebuilt (Railway redeploys when a variable changes).
4. **Settings → Networking → Generate Domain.** Enter **`3000`** as the target port. This is the link you'll share.

## 5. Allow the frontend to call the backend (CORS)

Back in the **backend** service: set `BACKEND_CORS_ORIGINS` = `https://<frontend-domain>` (https, no trailing slash, no path). The backend redeploys.

To keep testing locally against the deployed backend, add your local origin too, separated by a comma: `https://<frontend-domain>,http://localhost:3000`.

## 6. Verify end to end

1. Open `https://<frontend-domain>`, enter a passage, click **Analyze**. The translation, grammar and vocabulary should appear.
2. In Railway, open **Postgres → Data**. `model_runs` should have a new row with `success = true`, your model name, `french_analysis_v1`, token counts and a `prompt_hash`.
3. Click Analyze more than 10 times within a minute. You should see "You're sending requests too quickly..."

Then put the frontend link at the top of the README.

## Updating the site

Every push to `main` redeploys. To rebuild only the service whose code changed, set **Settings → Source → Watch Paths**: `/backend/**` for the backend and `/frontend/**` for the frontend.

## Troubleshooting

| Symptom | Likely cause |
|---|---|
| Browser shows "Could not reach the server" and the console mentions **CORS** | `BACKEND_CORS_ORIGINS` doesn't exactly match the frontend URL (https vs http, trailing slash) |
| Browser console shows requests going to `localhost:8000` | `NEXT_PUBLIC_API_BASE_URL` was missing when the frontend was built. Set it and redeploy the frontend |
| Railway shows "Application failed to respond" | The domain's target port doesn't match the service's `PORT` (backend `8000`, frontend `3000`), or the app crashed at startup. The Deploy Logs show the port it is listening on |
| Backend deploy fails its healthcheck | Check the backend's Deploy Logs. Usually `DATABASE_URL` isn't set to `${{Postgres.DATABASE_URL}}`, or a required variable (`OPENAI_API_KEY`, `OPENAI_MODEL`) is missing, which makes startup fail |
| "The translation service is unavailable" | OpenAI rejected the call: wrong key, model name not available to your account, or budget exhausted. The backend logs show the OpenAI error type and status |
| "This demo has reached its daily usage limit" | Working as intended. Raise `DAILY_ANALYSIS_LIMIT` if needed |

## What this deployment does *not* have (by choice)

No user accounts, no custom domain, no error monitoring service, no CI pipeline. These are reasonable later additions, but not needed for a working public demo.
