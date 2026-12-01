"""Business logic for one "Analyze" request: call the LLM, record the run, return the result.

This module knows nothing about HTTP (no status codes, no FastAPI imports).
That keeps it easy to test and reusable later, e.g. from a batch evaluation script
that calls analyze_passage() with LLMs configured for different prompt versions.
"""

import logging
import time
from decimal import Decimal

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.models.model_run import ModelRun
from app.schemas.analysis import AnalysisResult
from app.services.llm_service import FrenchAnalysisLLM, LLMServiceError
from app.services.pricing import estimate_cost_usd

logger = logging.getLogger(__name__)


def analyze_passage(
    english_text: str,
    llm: FrenchAnalysisLLM,
    db: Session,
    settings: Settings,
) -> AnalysisResult:
    logger.info(
        "Analysis started (chars=%d, model=%s, prompt=%s)", len(english_text), llm.model_name, llm.prompt.version
    )
    started = time.perf_counter()

    try:
        llm_output = llm.analyze(english_text)
    except LLMServiceError as exc:
        _record_failed_run(db, english_text, llm, _elapsed_ms(started), exc, settings)
        raise

    latency_ms = _elapsed_ms(started)
    run = ModelRun(
        input_text=english_text,
        model_name=llm.model_name,
        prompt_version=llm.prompt.version,
        prompt_hash=llm.prompt.hash,
        translation=llm_output.result.translation,
        analysis=llm_output.result.model_dump(),
        latency_ms=latency_ms,
        input_tokens=llm_output.input_tokens,
        output_tokens=llm_output.output_tokens,
        estimated_cost=_estimate_cost(llm_output.input_tokens, llm_output.output_tokens, settings),
        success=True,
    )
    try:
        db.add(run)
        db.commit()
    except SQLAlchemyError as exc:
        # The user already has a paid-for result, so don't throw it away. The price is a
        # gap in model_runs; this ERROR line is the only trace of it, so watch for it.
        db.rollback()
        logger.error(
            "Model run NOT saved, returning result anyway (%s; model=%s, prompt=%s, input_tokens=%s, output_tokens=%s)",
            type(exc).__name__, llm.model_name, llm.prompt.version, llm_output.input_tokens, llm_output.output_tokens,
        )
        return llm_output.result

    logger.info(
        "Analysis finished (run_id=%s, latency_ms=%d, input_tokens=%s, output_tokens=%s)",
        run.id, latency_ms, llm_output.input_tokens, llm_output.output_tokens,
    )
    return llm_output.result


def _record_failed_run(
    db: Session,
    english_text: str,
    llm: FrenchAnalysisLLM,
    latency_ms: int,
    error: LLMServiceError,
    settings: Settings,
) -> None:
    """Best effort: a failure to record a failure must not hide the original error."""
    try:
        db.add(
            ModelRun(
                input_text=english_text,
                model_name=llm.model_name,
                prompt_version=llm.prompt.version,
                prompt_hash=llm.prompt.hash,
                latency_ms=latency_ms,
                # Set when the provider billed us before failing; otherwise None.
                input_tokens=error.input_tokens,
                output_tokens=error.output_tokens,
                estimated_cost=_estimate_cost(error.input_tokens, error.output_tokens, settings),
                success=False,
                error_type=error.error_type,
            )
        )
        db.commit()
    except SQLAlchemyError as exc:
        db.rollback()
        logger.error("Failed to save failed model run: %s", type(exc).__name__)


def _estimate_cost(input_tokens: int | None, output_tokens: int | None, settings: Settings) -> Decimal | None:
    return estimate_cost_usd(
        input_tokens,
        output_tokens,
        settings.openai_input_price_per_1m_tokens,
        settings.openai_output_price_per_1m_tokens,
    )


def _elapsed_ms(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)
