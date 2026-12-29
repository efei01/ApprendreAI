"""Limits that protect the OpenAI bill once the demo is public.

Two layers, checked before the LLM is called:
1. Per client IP: at most RATE_LIMIT_PER_MINUTE requests per minute (stops one visitor
   or script from hammering the API).
2. Global: at most DAILY_ANALYSIS_LIMIT model runs per UTC day, counted from model_runs
   (caps the worst-case daily cost no matter how many IPs are used).

The real backstop is still the monthly budget limit set in the OpenAI dashboard.
"""

import logging
from datetime import UTC, datetime
from functools import lru_cache
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.db.session import get_db
from app.models.model_run import ModelRun
from app.services.rate_limit import SlidingWindowRateLimiter

logger = logging.getLogger(__name__)


@lru_cache
def get_ip_rate_limiter() -> SlidingWindowRateLimiter:
    """One shared limiter for the whole app (its memory is the request history)."""
    return SlidingWindowRateLimiter(max_requests=get_settings().rate_limit_per_minute, window_seconds=60)


def client_ip(request: Request) -> str:
    # Behind Railway's proxy every request comes from the proxy's address; Railway puts
    # the visitor's real address in X-Real-IP. Locally there is no proxy, so fall back.
    return request.headers.get("x-real-ip") or (request.client.host if request.client else "unknown")


def enforce_usage_limits(
    request: Request,
    limiter: Annotated[SlidingWindowRateLimiter, Depends(get_ip_rate_limiter)],
    db: Annotated[Session, Depends(get_db)],
    settings: Annotated[Settings, Depends(get_settings)],
) -> None:
    if not limiter.allow(client_ip(request)):
        logger.warning("Per-IP rate limit hit")
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="You're sending requests too quickly. Please wait a minute and try again.",
        )

    start_of_today = datetime.now(UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    runs_today = db.scalar(select(func.count()).select_from(ModelRun).where(ModelRun.created_at >= start_of_today))
    if runs_today is not None and runs_today >= settings.daily_analysis_limit:
        logger.warning("Daily analysis limit reached (%d runs today)", runs_today)
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            detail="This demo has reached its daily usage limit. Please try again tomorrow.",
        )
