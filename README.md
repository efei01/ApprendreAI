# ApprendreAI

## Live demo

[https://frontend-production-22bfc4a7.up.railway.app/](https://frontend-production-22bfc4a7.up.railway.app/).

Deployment steps are in [docs/deployment.md](docs/deployment.md).

## Overview

ApprendreAI is an AI-assisted French learning tool. You type an English passage and get back a natural French translation, the grammar concepts used in that translation (explained for an A1–B1 learner), and useful vocabulary. Every item is tagged with an approximate CEFR level.

Under the hood, a FastAPI backend sends the passage to an OpenAI model with a **versioned prompt** and a **strict output schema**. It validates the structured reply with Pydantic and records every model run (successful or failed) in PostgreSQL, including model name, prompt version, latency and token usage.

This is **Milestone 1**: the smallest complete, production-style vertical slice. The `model_runs` table is deliberately designed as the foundation for later work on evaluating prompts and models.

## Architecture

```mermaid
flowchart TD
    B[Browser] -->|loads page| F[Next.js frontend :3000]
    B -->|POST /api/v1/analyze JSON| A[FastAPI backend :8000]
    A -->|prompt + JSON schema| L[OpenAI API]
    L -->|structured JSON| A
    A -->|Pydantic validation| A
    A -->|INSERT model_runs| D[(PostgreSQL)]
    A -->|validated JSON| B
```

The browser downloads the page from the Next.js server, then calls the FastAPI backend **directly** (allowed via CORS). Only the backend knows the OpenAI API key.

A step-by-step walkthrough is in [docs/architecture.md](docs/architecture.md), the reasoning behind design choices is in [docs/decisions.md](docs/decisions.md), and hosting it publicly on Railway is covered in [docs/deployment.md](docs/deployment.md).

## Technology stack

| Technology | Role |
|---|---|
| **Next.js 16 + React 19 + TypeScript** | Web UI: input form, loading and error states, result display |
| **Plain CSS** | Styling (no UI framework needed yet) |
| **FastAPI** | Python web framework: HTTP routes, dependency injection, OpenAPI docs |
| **Pydantic** | Validates request bodies, LLM output and configuration |
| **OpenAI Python SDK (Responses API)** | Calls the LLM with Structured Outputs (`responses.parse`) |
| **SQLAlchemy 2** | ORM: Python classes ↔ database tables, session management |
| **psycopg 3** | PostgreSQL driver used by SQLAlchemy |
| **Alembic** | Versioned database schema migrations |
| **PostgreSQL 17** | Stores every model run |
| **Docker + Docker Compose** | Runs frontend, backend and database together with one command |
| **pytest** | Backend tests (LLM mocked, no paid API calls) |

## Project structure

```text
.
├── backend/
│   ├── app/
│   │   ├── main.py                  # creates the FastAPI app, CORS, routers
│   │   ├── api/
│   │   │   ├── dependencies.py      # builds the OpenAI-backed service (swappable in tests)
│   │   │   └── routes/              # analyze.py (POST /api/v1/analyze), health.py (GET /health)
│   │   ├── core/                    # config.py (env settings), logging.py
│   │   ├── db/                      # base.py (ORM base), session.py (engine + per-request session)
│   │   ├── models/model_run.py      # SQLAlchemy model for the model_runs table
│   │   ├── schemas/analysis.py      # Pydantic request + structured-output schemas
│   │   ├── prompts/                 # prompt.py (Prompt class + hash), french_analysis.py (v1)
│   │   └── services/
│   │       ├── analysis_service.py  # orchestration: call LLM -> save run -> return result
│   │       ├── llm_service.py       # the only module that talks to OpenAI
│   │       └── pricing.py           # optional cost estimate from configured prices
│   ├── alembic/                     # migrations (versions/0001_create_model_runs.py)
│   ├── tests/                       # pytest suite
│   ├── Dockerfile, start.sh         # image; runs `alembic upgrade head` then uvicorn
│   └── requirements*.txt
├── frontend/
│   ├── src/app/page.tsx             # the page: form, state, loading/error handling
│   ├── src/components/AnalysisResultView.tsx  # renders translation/grammar/vocabulary
│   ├── src/lib/api.ts               # fetch call to the backend + error messages
│   ├── src/lib/types.ts             # TypeScript mirror of the backend schema
│   ├── src/lib/limits.ts            # input length limit (kept equal to the backend's by a test)
│   └── Dockerfile
├── docs/                            # architecture.md, decisions.md, deployment.md
├── docker-compose.yml
└── .env.example
```

## Local setup

Prerequisites: [Docker Desktop](https://www.docker.com/products/docker-desktop/) running, plus an OpenAI API key. Python 3.12+ is needed only to run the tests outside Docker.

**1. Clone**

```bash
git clone <your-repo-url> ApprendreAI
cd ApprendreAI
```

**2. Configure environment**

```bash
cp .env.example .env
```

Edit `.env` and set at least `OPENAI_API_KEY` (and optionally `OPENAI_MODEL`).

**3. Build and start everything**

```bash
docker compose up --build
```

On startup the backend applies database migrations automatically (`alembic upgrade head`).

**4. Open the application**

- App: <http://localhost:3000>
- API docs (Swagger UI, generated by FastAPI): <http://localhost:8000/docs>
- Health check: <http://localhost:8000/health>

**5. Stop**

Press `Ctrl+C`, or run `docker compose down`. Data is kept in the `postgres_data` volume. `docker compose down -v` deletes it.

**6. Run tests** (see [Testing](#testing))

```bash
cd backend
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
pytest
```

## Environment variables

All variables live in a single `.env` file at the repo root. `docker-compose.yml` passes each service **only** the variables it needs.

| Variable | Used by | Secret? | Purpose |
|---|---|---|---|
| `OPENAI_API_KEY` | backend | **yes** | Authenticates calls to OpenAI |
| `OPENAI_MODEL` | backend | no | Model name, e.g. `gpt-5-mini`. Must support Structured Outputs |
| `OPENAI_INPUT_PRICE_PER_1M_TOKENS` | backend | no | Optional. USD per 1M input tokens, for `estimated_cost` |
| `OPENAI_OUTPUT_PRICE_PER_1M_TOKENS` | backend | no | Optional. USD per 1M output tokens. If either price is blank, cost is stored as `NULL` |
| `POSTGRES_USER` / `POSTGRES_PASSWORD` / `POSTGRES_DB` | db, backend | password: yes (local only) | Create the database. Compose builds the backend's `DATABASE_URL` from them |
| `DATABASE_URL` | backend | yes | Set automatically by Compose (`postgresql+psycopg://...@db:5432/...`); set it yourself only when running the backend outside Docker |
| `BACKEND_CORS_ORIGINS` | backend | no | Comma-separated browser origins allowed to call the API (default `http://localhost:3000`) |
| `RATE_LIMIT_PER_MINUTE` | backend | no | Max `/analyze` requests per client IP per minute (default `10`) |
| `DAILY_ANALYSIS_LIMIT` | backend | no | Max model runs per UTC day, all visitors combined (default `300`). Caps the worst-case OpenAI spend |
| `NEXT_PUBLIC_API_BASE_URL` | frontend (build time) | **never** | URL the *browser* uses to reach the backend (default `http://localhost:8000`) |

**Why `NEXT_PUBLIC_` variables must never hold secrets:** Next.js copies any variable starting with `NEXT_PUBLIC_` into the JavaScript bundle that is sent to every visitor's browser. Anyone can read it with "View source". That's fine for a URL and catastrophic for an API key. That is why the OpenAI key lives only in the backend container, and the browser talks to our backend rather than to OpenAI. Note that `NEXT_PUBLIC_` values are baked in at build time, so after changing one, rebuild with `docker compose up --build`.

## API

### `POST /api/v1/analyze`

Request:

```bash
curl -X POST http://localhost:8000/api/v1/analyze \
  -H "Content-Type: application/json" \
  -d '{"text": "I started learning French last month."}'
```

```json
{ "text": "I started learning French last month." }
```

`text` is trimmed and must be 1–2000 characters.

Response `200 OK` (example):

```json
{
  "translation": "J'ai commencé à apprendre le français le mois dernier.",
  "grammar_points": [
    {
      "phrase": "J'ai commencé",
      "concept": "passé composé",
      "explanation": "The passé composé describes a completed action in the past. It is formed with avoir + past participle.",
      "level": "A2"
    }
  ],
  "vocabulary": [
    { "french": "le mois dernier", "english": "last month", "level": "A2" }
  ]
}
```

`level` is always one of `A1 A2 B1 B2 C1 C2`.

Errors (all return `{"detail": ...}`):

| Status | When |
|---|---|
| `422` | Empty, whitespace-only, missing, or over-2000-character `text` |
| `429` | Too many requests from this IP in the last minute, or the daily limit for the whole site is reached. The OpenAI call is not made |
| `502` | OpenAI call failed (network, auth, rate limit) or returned invalid structured output |

If the analysis succeeds but the database write fails, the result is still returned (`200`), and the backend logs an `ERROR` line containing "Model run NOT saved". That row is missing from `model_runs`.

### `GET /health`

Returns `200 {"status": "ok", "database": "ok"}`, or `503 {"status": "error", "database": "unreachable"}` if PostgreSQL can't be reached.

## Database

One table, `model_runs`, gets one row per LLM call, **including failed calls** (so failure rates can be measured later).

| Column | Type | Notes |
|---|---|---|
| `id` | integer PK | |
| `created_at` | timestamptz | set by the database; indexed |
| `input_text` | text | the user's English passage |
| `model_name` | varchar | value of `OPENAI_MODEL` |
| `prompt_version` | varchar | e.g. `french_analysis_v2`; indexed |
| `prompt_hash` | varchar(64), nullable | SHA-256 of the prompt text; detects a prompt edited without a version bump. Null on rows created before migration 0002 |
| `translation` | text, nullable | null when the run failed |
| `analysis` | jsonb, nullable | the full validated result (translation + grammar + vocabulary) |
| `latency_ms` | integer | wall-clock time of the LLM call |
| `input_tokens` / `output_tokens` | integer, nullable | as reported by OpenAI, also on failed runs that were billed; null if unavailable |
| `estimated_cost` | numeric(12,6), nullable | USD; null unless prices are configured |
| `success` | boolean | |
| `error_type` | varchar, nullable | `llm_provider_error` or `llm_invalid_output` |

Inspect it:

```bash
docker compose exec db psql -U apprendre -d apprendre -c "SELECT id, created_at, model_name, prompt_version, success, error_type, latency_ms, input_tokens, output_tokens FROM model_runs ORDER BY id DESC LIMIT 10;"
```

(Use your own `POSTGRES_USER`/`POSTGRES_DB` if you changed them.)

The schema is managed by **Alembic**. To change it, edit `app/models/model_run.py`, then generate and review a migration:

```bash
cd backend
source .venv/bin/activate
DATABASE_URL=postgresql+psycopg://apprendre:change-me-local-only@localhost:5432/apprendre alembic revision --autogenerate -m "describe change"
```

Review the new file in `alembic/versions/`, then restart the backend (`docker compose up --build backend`). Its startup runs `alembic upgrade head`.

## Testing

```bash
cd backend
source .venv/bin/activate   # after the one-time setup shown above
pytest -v
```

The default suite (71 tests) runs in under a second, needs no Docker, and **never calls OpenAI**:

- `test_health.py`: `/health` OK and database-unreachable cases
- `test_schemas.py`: valid analysis passes; malformed analysis (missing fields, bad CEFR level, wrong types, extra fields, truncated JSON) fails; request validation
- `test_analyze.py`: endpoint with a fake LLM covers success and DB row contents, empty/too-long input, LLM failure, invalid LLM output, tokens/cost on billed failures, DB write failure (result still returned)
- `test_llm_service.py`: the OpenAI wrapper against a mocked client (parsing, usage, refusals, schema errors, API errors)
- `test_prompt.py`: prompt formatting and hash behavior
- `test_limits_sync.py`: the frontend's `MAX_INPUT_CHARS` (`frontend/src/lib/limits.ts`) equals the backend's
- `test_usage_limits.py`: per-IP rate limiter (incl. `X-Real-IP`), daily cap, 429 responses that never reach the LLM
- `test_evaluation.py`: the evaluation checks and runner, with a fake LLM
- `test_pricing.py`, `test_config.py`: cost estimate and settings parsing

Tests use in-memory SQLite instead of PostgreSQL to stay fast and dependency-free.

### Opt-in end-to-end test (real Postgres + real OpenAI)

`tests/test_e2e.py` is marked `e2e` and skipped by default. It checks the running stack's health, that the Alembic migrations match the models in the real Postgres, and makes **one real, billed** request to `/api/v1/analyze`. Then it confirms the stored row: success, prompt version and hash, tokens, and JSONB equal to the response.

```bash
docker compose up --build -d
cd backend
E2E_DATABASE_URL=postgresql+psycopg://<POSTGRES_USER>:<POSTGRES_PASSWORD>@localhost:5432/<POSTGRES_DB> pytest -m e2e -v
```

The OpenAI key is not needed in your shell: the backend container already has it from `.env`. pytest does not read `.env`, which is why the database URL is passed explicitly.

**Not yet covered:** frontend tests.

## Evaluation

`backend/evaluation/` runs a prompt over a fixed set of learner passages (`passages.json`) and scores the outputs with code (`checks.py`):

- **Misquoted grammar phrases:** the prompt says to quote the translation exactly, so a phrase that isn't in it is an error
- **Style rules added in v2:** grammar labels in English (French term only in brackets), explanations entirely in English, quotes of at most 6 words. Language is detected with word lists, so treat these as rough counts
- **Counts:** 2-5 grammar points and 4-10 vocabulary items, the prompt's "typical" ranges
- **Vocabulary to review:** items not found word for word. Dictionary forms are allowed (*aller* for *vais*), so a person has to decide
- **Failures, latency, tokens and cost**

It does **not** measure whether the French is correct or the explanations are good.

From the repo root, check the plan first (no OpenAI calls):

```bash
docker compose up --build -d
docker compose run --rm -v "$PWD/backend/evaluation:/app/evaluation" backend python -m evaluation.run --dry-run
```

Remove `--dry-run` for the real run, and choose the prompt with `--prompt french_analysis_v1` or `--prompt french_analysis_v2`: **one billed OpenAI call per passage per repeat** (`--repeats`, default 1). Full outputs go to `backend/evaluation/results/`, and each call is also saved in the local `model_runs` table.

After changing `checks.py`, re-check saved outputs without calling OpenAI by adding `--rescore evaluation/results/<file>.json`.

Compare two saved results files, passage by passage (no OpenAI calls), from `backend/` with the virtual environment active:

```bash
python -m evaluation.compare evaluation/results/<v1 file>.json evaluation/results/<v2 file>.json
```

The web app uses `CURRENT_PROMPT` in `app/prompts/french_analysis.py`, currently v2.

Passages marked `dev` are for finding problems and improving the prompt. `test` passages (`--split test`) are only for the final comparison, so a prompt isn't judged on the examples it was tuned on.

### Results: prompt v1 vs v2

v2 was written to fix problems seen in v1's `dev` outputs, then frozen (commit `04f0eee`) before the `test` passages were run. Setup: 10 unseen passages, 3 runs each per prompt, `gpt-6-luna`.

| | v1 | v2 |
|---|---|---|
| **Grammar points breaking at least one rule** (mean per passage) | 45% | **2%** |
| Labels in French | 25 of 85 | 1 of 82 |
| Quotes over 6 words | 23 of 85 | 1 of 82 |
| Explanations in French | 1 of 85 | 0 of 82 |
| Misquoted phrases | 1 of 85 | 0 of 82 |
| Failed runs | 0 of 30 | 0 of 30 |
| Cost for 30 runs | $0.0137 | $0.0149 |

Mean change in the first row: **-43 percentage points**, 95% bootstrap interval -57 to -31. Runs are combined per passage first, because repeats of one passage aren't independent samples. One passage ("Hiking.") is left out because v2 gave it no grammar points.

What this does and doesn't show:

- v2 follows the formatting rules much more reliably on new passages, for about 9% more cost. Most of these rules were never stated in v1.
- It doesn't show that v2's French or explanations are better. Both versions still make occasional factual mistakes that these checks can't see.
- The sample is small, so the interval is approximate. The French-label check also raised one false alarm per prompt (it flagged *avec* where that was the word being taught).

In `results/`, two earlier `v2_dev` files come from drafts of v2. The final prompt's `prompt_hash` starts with `b09413b546`.

## Future milestones (not implemented)

- **LLM judge:** score translation and explanation quality, which the automatic checks above can't
- **Model comparison:** weigh quality against cost and speed with the same evaluation
- **RAG:** a French grammar knowledge base to ground explanations
- **Deep-learning experiments:** PyTorch / Hugging Face models
- **Personalization:** user profiles, learning history, tailored exercises
- **Agentic workflows:** tool-using tutors
- **Analytics pipelines:** dbt / warehouse models over the interaction data
- **Monitoring:** error tracking and alerts for the deployed site
