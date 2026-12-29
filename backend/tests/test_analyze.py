from decimal import Decimal
from unittest.mock import MagicMock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from app.api.dependencies import get_llm_service
from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.main import app
from app.models.model_run import ModelRun
from app.prompts.french_analysis import FRENCH_ANALYSIS_V1
from app.schemas.analysis import MAX_INPUT_CHARS
from app.services.llm_service import LLMOutputValidationError, LLMProviderError
from tests.conftest import VALID_ANALYSIS, FakeLLM

ENDPOINT = "/api/v1/analyze"


def _runs(db: Session) -> list[ModelRun]:
    return list(db.scalars(select(ModelRun)))


def test_analyze_returns_structured_result(client: TestClient, fake_llm: FakeLLM) -> None:
    response = client.post(ENDPOINT, json={"text": "I started learning French last month."})

    assert response.status_code == 200
    assert response.json() == VALID_ANALYSIS
    assert fake_llm.calls == ["I started learning French last month."]


def test_analyze_saves_successful_run(client: TestClient, db_session: Session) -> None:
    client.post(ENDPOINT, json={"text": "I started learning French last month."})

    [run] = _runs(db_session)
    assert run.success is True
    assert run.error_type is None
    assert run.input_text == "I started learning French last month."
    assert run.model_name == "fake-model"
    assert run.prompt_version == FRENCH_ANALYSIS_V1.version
    assert run.prompt_hash == FRENCH_ANALYSIS_V1.hash
    assert run.translation == VALID_ANALYSIS["translation"]
    assert run.analysis == VALID_ANALYSIS
    assert run.input_tokens == 120
    assert run.output_tokens == 80
    assert run.latency_ms is not None and run.latency_ms >= 0
    assert run.estimated_cost is None  # no prices configured in tests


def test_analyze_rejects_empty_text(client: TestClient, fake_llm: FakeLLM) -> None:
    response = client.post(ENDPOINT, json={"text": "   "})
    assert response.status_code == 422
    assert fake_llm.calls == []  # the LLM is never called for invalid input


def test_analyze_rejects_missing_text_field(client: TestClient) -> None:
    assert client.post(ENDPOINT, json={}).status_code == 422


def test_analyze_rejects_text_over_limit(client: TestClient, fake_llm: FakeLLM) -> None:
    response = client.post(ENDPOINT, json={"text": "a" * (MAX_INPUT_CHARS + 1)})
    assert response.status_code == 422
    assert fake_llm.calls == []


def test_analyze_llm_provider_failure(client: TestClient, db_session: Session) -> None:
    app.dependency_overrides[get_llm_service] = lambda: FakeLLM(error=LLMProviderError("boom"))

    response = client.post(ENDPOINT, json={"text": "Hello."})

    assert response.status_code == 502
    assert "unavailable" in response.json()["detail"]
    assert "boom" not in response.text  # internal details are not leaked
    [run] = _runs(db_session)
    assert run.success is False
    assert run.error_type == "llm_provider_error"
    assert run.translation is None
    assert run.prompt_hash == FRENCH_ANALYSIS_V1.hash
    assert run.input_tokens is None  # the call never reached the model


def test_analyze_invalid_llm_output(client: TestClient, db_session: Session) -> None:
    app.dependency_overrides[get_llm_service] = lambda: FakeLLM(error=LLMOutputValidationError("bad"))

    response = client.post(ENDPOINT, json={"text": "Hello."})

    assert response.status_code == 502
    assert "invalid response" in response.json()["detail"]
    [run] = _runs(db_session)
    assert run.success is False
    assert run.error_type == "llm_invalid_output"


def test_failed_run_records_billed_tokens_and_cost(client: TestClient, db_session: Session) -> None:
    # The model answered (and billed us) but produced no usable output.
    error = LLMOutputValidationError("no output", input_tokens=300, output_tokens=40)
    app.dependency_overrides[get_llm_service] = lambda: FakeLLM(error=error)
    prices = Settings(openai_input_price_per_1m_tokens=Decimal("1.00"), openai_output_price_per_1m_tokens=Decimal("10.00"))
    app.dependency_overrides[get_settings] = lambda: prices

    response = client.post(ENDPOINT, json={"text": "Hello."})

    assert response.status_code == 502
    [run] = _runs(db_session)
    assert run.success is False
    assert (run.input_tokens, run.output_tokens) == (300, 40)
    # 300 * $1/1M + 40 * $10/1M = $0.0007
    assert run.estimated_cost == Decimal("0.000700")


def test_analyze_database_write_failure_still_returns_result(
    client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    broken_session = MagicMock()
    broken_session.scalar.return_value = 0  # runs today, for the daily-limit check
    broken_session.commit.side_effect = OperationalError("INSERT", {}, Exception("disk full"))
    app.dependency_overrides[get_db] = lambda: broken_session

    response = client.post(ENDPOINT, json={"text": "Hello."})

    # The paid-for result is returned; the lost row is reported as an ERROR log.
    assert response.status_code == 200
    assert response.json() == VALID_ANALYSIS
    broken_session.rollback.assert_called_once()
    assert any(r.levelname == "ERROR" and "NOT saved" in r.getMessage() for r in caplog.records)
