from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.api.usage_limits import get_ip_rate_limiter
from app.core.config import Settings, get_settings
from app.main import app
from app.models.model_run import ModelRun
from app.services.rate_limit import SlidingWindowRateLimiter
from tests.conftest import FakeLLM

ENDPOINT = "/api/v1/analyze"


class FakeClock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


def test_limiter_blocks_after_max_requests_and_recovers_after_window() -> None:
    clock = FakeClock()
    limiter = SlidingWindowRateLimiter(max_requests=2, window_seconds=60, clock=clock)

    assert limiter.allow("1.1.1.1") and limiter.allow("1.1.1.1")
    assert not limiter.allow("1.1.1.1")
    assert limiter.allow("2.2.2.2")  # other clients are counted separately

    clock.now += 61
    assert limiter.allow("1.1.1.1")


def _use_limiter(max_requests: int) -> None:
    limiter = SlidingWindowRateLimiter(max_requests=max_requests, window_seconds=60)
    app.dependency_overrides[get_ip_rate_limiter] = lambda: limiter


def test_endpoint_returns_429_when_ip_limit_exceeded(client: TestClient, fake_llm: FakeLLM) -> None:
    _use_limiter(max_requests=1)

    assert client.post(ENDPOINT, json={"text": "Hello."}).status_code == 200
    response = client.post(ENDPOINT, json={"text": "Hello again."})

    assert response.status_code == 429
    assert "too quickly" in response.json()["detail"]
    assert len(fake_llm.calls) == 1  # the blocked request never reached the LLM


def test_ip_limit_uses_x_real_ip_header(client: TestClient) -> None:
    _use_limiter(max_requests=1)

    first = client.post(ENDPOINT, json={"text": "Hello."}, headers={"X-Real-IP": "203.0.113.1"})
    second_visitor = client.post(ENDPOINT, json={"text": "Hello."}, headers={"X-Real-IP": "203.0.113.2"})
    first_again = client.post(ENDPOINT, json={"text": "Hello."}, headers={"X-Real-IP": "203.0.113.1"})

    assert (first.status_code, second_visitor.status_code, first_again.status_code) == (200, 200, 429)


def test_endpoint_returns_429_when_daily_limit_reached(
    client: TestClient, db_session: Session, fake_llm: FakeLLM
) -> None:
    app.dependency_overrides[get_settings] = lambda: Settings(daily_analysis_limit=2)
    for _ in range(2):  # two runs already recorded today (failed runs count too)
        db_session.add(ModelRun(input_text="x", model_name="m", prompt_version="v", success=False))
    db_session.commit()

    response = client.post(ENDPOINT, json={"text": "Hello."})

    assert response.status_code == 429
    assert "daily usage limit" in response.json()["detail"]
    assert fake_llm.calls == []
