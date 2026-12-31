# Engineering decisions (Milestone 1)

Short records of the non-trivial choices, so they can be revisited deliberately later.

---

### 1. Repository layout: the repo root *is* the project

**Decision:** Put `frontend/`, `backend/`, `docs/` directly in the repo root instead of a nested `french-ai-tutor/` folder.
**Why:** The git repository already exists as `ApprendreAI`. An extra folder level would add nothing.
**Alternative:** The nested folder from the original plan.
**Why not yet:** It would only matter if the repo held several unrelated projects.

### 2. Alembic migrations from day one

**Decision:** Manage the schema with Alembic (one migration, `0001_create_model_runs`), applied automatically by `backend/start.sh` before the server starts.
**Why:** The schema *will* change (users, exercises, evaluation tables). Alembic makes each change a reviewed, versioned file, and `alembic check` confirms models and migrations agree. Setup is small: `alembic.ini`, `env.py` and one migration file.
**Alternative:** `Base.metadata.create_all()` at startup.
**Why not:** `create_all` can create tables but never alter them. The first column change would force a switch to Alembic anyway, and possibly lose data.

*Caveat:* running migrations on app startup is fine for one backend container. With several replicas you'd run migrations as a separate deploy step.

### 3. Synchronous endpoints, SQLAlchemy and OpenAI client

**Decision:** Plain `def` route handlers with the sync SQLAlchemy session and sync `openai.OpenAI` client.
**Why:** FastAPI runs `def` handlers in a thread pool, so a slow LLM call doesn't block other requests. At this scale it performs fine, and sync code is easier to read, debug and test.
**Alternative:** `async def` throughout, with `AsyncOpenAI` and SQLAlchemy's async engine.
**Why not yet:** Async pays off with very high concurrency or many parallel calls per request (e.g. fanning out to several models during evaluation). It's a contained change in `llm_service.py`, `session.py` and the route when that need arrives.

### 4. OpenAI Responses API with `responses.parse(text_format=...)`

**Decision:** Use the SDK's Structured Outputs helper with our Pydantic model `AnalysisResult`.
**Why:** It's the current recommended approach. The SDK converts the model into a strict JSON schema, the API makes the model follow it, and the SDK validates the reply back into a typed object. No Markdown or regex parsing. The CEFR level is a `Literal[...]`, so it becomes an enum the model must respect.
**Alternative:** Chat Completions with `response_format`, or JSON mode plus manual parsing.
**Why not:** Chat Completions works but Responses is OpenAI's primary API now. JSON mode doesn't enforce the schema.

### 5. Store the full result as JSONB, plus `translation` as a column

**Decision:** `model_runs.analysis` (JSONB) holds the complete validated result. `translation` is also stored as its own text column.
**Why:** Grammar points and vocabulary are nested lists. JSONB keeps the exact output for future evaluation (re-scoring old runs, comparing prompt versions) without designing extra tables now, and PostgreSQL can still query inside it. `translation` is a column because it's the most-used field.
**Alternative:** Normalized `grammar_points` and `vocabulary_items` tables with foreign keys.
**Why not yet:** No feature queries individual grammar points yet. When analytics needs it, a dbt model or migration can flatten the JSONB.

### 6. Record failed runs too

**Decision:** Failed LLM calls create a row with `success=false` and `error_type` (`llm_provider_error` or `llm_invalid_output`).
**Why:** "How often does prompt v2 produce invalid output?" is a core evaluation question, and you can't answer it if failures disappear.
**Alternative:** Only log failures.
**Why not:** Logs are hard to aggregate. A table is directly queryable.

### 7. If the database write fails, still return the result (changed in Milestone 2 prep)

**Decision:** If the LLM succeeded but saving fails, roll back, log an `ERROR` ("Model run NOT saved..."), and return the result with `200`.
**Why:** The result is already paid for and correct. Failing the request throws it away and makes the user pay again on retry.
**Trade-off:** `model_runs` can have gaps that nothing in the table reveals, so the `ERROR` log line is the only record. Watch for it.
**Previous choice:** Respond `500`. That kept the table complete but discarded good results.
**Later:** A retry queue or outbox would remove the gaps if the database ever becomes unreliable.

### 7b. Failed runs keep billed token counts

**Decision:** When OpenAI answers but the answer is unusable (no parsed output: a refusal or an incomplete response), the token counts travel on the exception and are stored on the failed row, along with `estimated_cost`.
**Why:** Those calls are billed. Leaving their tokens `NULL` would make cost totals undercount exactly the runs a worse prompt produces more of.
**Limit:** When the SDK itself raises a schema `ValidationError`, it never hands us the response, so tokens stay `NULL` for that case.

### 8. Cost estimation is opt-in via configuration

**Decision:** `estimated_cost` is computed only if `OPENAI_INPUT_PRICE_PER_1M_TOKENS` and `OPENAI_OUTPUT_PRICE_PER_1M_TOKENS` are set. Otherwise it is `NULL`. Token counts are always stored when OpenAI reports them.
**Why:** Prices differ per model and change over time. Hard-coding them would silently go stale. Tokens are the ground truth, and cost can be recomputed later.
**Alternative:** A built-in price table per model.
**Why not yet:** It needs maintenance and adds little until cost is analyzed.

### 9. The browser calls FastAPI directly, with an explicit CORS allow-list

**Decision:** The frontend calls `NEXT_PUBLIC_API_BASE_URL` (`http://localhost:8000`) from the browser. FastAPI allows only origins in `BACKEND_CORS_ORIGINS`.
**Why:** It's the simplest setup that keeps a clear frontend/backend separation, and the API key stays in the backend either way.
**Alternative:** A Next.js server-side route (`/api/analyze`) that proxies to FastAPI. Same origin, so no CORS needed.
**Why not yet:** It adds a second server hop and more code. It may be worth it at deployment time (one public domain).

### 10. Production Next.js build in Docker (standalone output)

**Decision:** The frontend image runs `next build` and serves the standalone output, with `NEXT_PUBLIC_API_BASE_URL` passed as a build argument.
**Why:** It matches how the app would really be deployed and starts fast. Build-time inlining of `NEXT_PUBLIC_` values is how Next.js works, and it's safe because they aren't secret.
**Alternative:** Run `next dev` in the container with hot reload.
**Why not yet:** It's convenient for UI work, but less production-like. For heavy frontend iteration, you can install Node locally and run `npm run dev` against the Dockerized backend.

### 10b. Prompts are injectable objects with a content hash

**Decision:** A prompt is a `Prompt(version, instructions, user_template)` object (`app/prompts/prompt.py`) passed into `FrenchAnalysisLLM`. The service stores `llm.prompt.version` and `llm.prompt.hash` (SHA-256 of the prompt text) on every row, successful or failed. The web app uses `CURRENT_PROMPT`.
**Why:** Evaluation needs to run v1 and v2 side by side in one script (`FrenchAnalysisLLM(client, model, FRENCH_ANALYSIS_V2)`) through the same `analyze_passage()`. The hash catches a prompt edited in place without a version bump. Python's built-in `hash()` can't be used because it is randomized per process.
**Alternative:** Module constants imported directly by the service.
**Why not:** They hard-wire one version into the code path.

### 10c. Public demo on Railway, protected by in-app usage limits

**Decision:** Host the three containers on Railway (frontend, backend, managed Postgres), deploying the existing Dockerfiles from GitHub. Protect the OpenAI bill with three layers: an OpenAI project budget limit, a global `DAILY_ANALYSIS_LIMIT` counted from `model_runs`, and an in-memory per-IP `RATE_LIMIT_PER_MINUTE`.
**Why:** The goal is a public site that anyone can open and try. Railway runs Dockerfiles as-is, so local and deployed setups stay nearly identical. The daily cap reuses the existing table, so it needs no new infrastructure, and it bounds the worst-case cost however many IPs a visitor uses. The visitor's IP comes from Railway's `X-Real-IP` header.
**Alternative:** A Redis-backed limiter (e.g. slowapi with Redis), or putting the site behind a login.
**Why not yet:** With a single backend instance, in-memory counting is correct. Redis only becomes necessary with several replicas. A login would add friction for anyone who just wants to try the app.
**Caveats:** The per-IP counters reset when the backend restarts. Requests that fail validation also count toward the per-IP limit, which is harmless.
**Migrations:** These still run in `start.sh` on each deploy rather than in Railway's pre-deploy command, so local and deployed startup are identical. That's fine with one replica.

### 10d. Prompt v2 chosen with a small dev/test evaluation

**Decision:** The web app uses `french_analysis_v2`. It was tuned on 16 `dev` passages, frozen, then compared with v1 on 10 `test` passages, 3 runs each. Grammar points breaking a formatting rule fell from 45% to 2% (see README, "Results").
**Why:** Model outputs vary between runs, so judging a prompt from one or two examples is unreliable. Testing on passages that weren't used for tuning shows whether the improvement carries over.
**Alternative:** An evaluation framework or hosted service, or an LLM judge from the start.
**Why not yet:** Code can check these rules for free. A judge is the next step for translation and explanation quality, but its scores have to be checked against a person's first.
**Known gap:** The `concept` field in `app/schemas/analysis.py` still gives "passé composé" as its example, which disagrees with v2's label style. It was left alone because the schema is sent with every prompt, so changing it would have affected v1 and v2 at once.

### 11. Unit tests use SQLite and a fake LLM

**Decision:** Tests replace `get_db` with an in-memory SQLite session and `get_llm_service` with a `FakeLLM`, using FastAPI's `dependency_overrides`.
**Why:** The tests are fast (under a second), free, need no Docker, and still exercise real routing, validation, ORM inserts and error handling. The `analysis` column is `JSON` with a `JSONB` variant on PostgreSQL, so the same model works on both.
**Alternative:** Run tests against a real PostgreSQL (e.g. a test database in Compose, or testcontainers).
**Gap, now covered by an opt-in test:** SQLite doesn't enforce `String(n)` lengths or JSONB behavior, and can't detect migration drift. `tests/test_e2e.py` (`pytest -m e2e`) runs against the real Docker stack for those, at the cost of one real OpenAI call.
