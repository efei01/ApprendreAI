"""Opt-in end-to-end test against the real stack: Docker Postgres + migrations + OpenAI.

It catches what the fast SQLite/fake-LLM tests cannot:
- PostgreSQL-only behavior (JSONB, String(n) length limits SQLite ignores),
- drift between the ORM models and the Alembic migrations,
- OpenAI actually accepting our strict schema and returning valid output.

How to run (costs one small OpenAI call):
    docker compose up --build -d          # from the repo root; the backend reads the key from .env
    cd backend
    E2E_DATABASE_URL=postgresql+psycopg://<user>:<password>@localhost:5432/<db> pytest -m e2e -v

The OpenAI key is NOT needed in your shell: the test talks to the running backend
container over HTTP, and that container already has the key.
"""

import os

import httpx
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.models.model_run import ModelRun
from app.prompts.french_analysis import CURRENT_PROMPT
from app.schemas.analysis import AnalysisResult

pytestmark = pytest.mark.e2e

API_BASE_URL = os.environ.get("E2E_API_BASE_URL", "http://localhost:8000")
PASSAGE = "I recently started learning French because I hope to visit France next summer."


@pytest.fixture(scope="module")
def database_url() -> str:
    url = os.environ.get("E2E_DATABASE_URL")
    if not url:
        pytest.fail("Set E2E_DATABASE_URL to the Docker Postgres, e.g. postgresql+psycopg://user:pw@localhost:5432/db")
    return url


def test_stack_is_healthy() -> None:
    response = httpx.get(f"{API_BASE_URL}/health", timeout=10)
    assert response.json() == {"status": "ok", "database": "ok"}


def test_migrations_match_models(database_url: str, monkeypatch: pytest.MonkeyPatch) -> None:
    # alembic/env.py reads DATABASE_URL; point it at the real Postgres for this check.
    monkeypatch.setenv("DATABASE_URL", database_url)
    # Raises if the database is not at the latest revision or the models differ from it.
    command.check(Config("alembic.ini"))


def test_real_analysis_is_returned_and_stored(database_url: str) -> None:
    engine = create_engine(database_url)
    with Session(engine) as db:
        last_id_before = db.scalar(select(func.max(ModelRun.id))) or 0

    response = httpx.post(f"{API_BASE_URL}/api/v1/analyze", json={"text": PASSAGE}, timeout=120)

    assert response.status_code == 200, response.text
    result = AnalysisResult.model_validate(response.json())
    assert result.translation.strip()
    assert result.grammar_points and result.vocabulary

    with Session(engine) as db:
        new_runs = db.scalars(select(ModelRun).where(ModelRun.id > last_id_before, ModelRun.input_text == PASSAGE)).all()
    engine.dispose()

    assert len(new_runs) == 1
    run = new_runs[0]
    assert run.success is True
    assert run.prompt_version == CURRENT_PROMPT.version
    # Fails if the running container was built from different prompt text than this checkout.
    assert run.prompt_hash == CURRENT_PROMPT.hash
    assert run.analysis == response.json()
    assert run.input_tokens and run.output_tokens
    assert run.latency_ms and run.latency_ms > 0
