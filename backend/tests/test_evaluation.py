"""The evaluation checks and runner, without calling OpenAI."""

import time
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.db.base import Base
from app.schemas.analysis import AnalysisResult, AnalyzeRequest
from app.services.llm_service import LLMAnalysis, LLMOutputValidationError
from evaluation.checks import appears_in, check_analysis, has_french_label, has_french_sentence
from evaluation.compare import bootstrap_interval, violation_rates
from evaluation.run import evaluate_all, evaluate_once, load_passages, summarize
from tests.conftest import FakeLLM

PASSAGE = {"id": "example", "split": "dev", "text": "I started learning French last month."}


def make_result(translation: str, phrases: list[str], vocabulary: list[str]) -> AnalysisResult:
    return AnalysisResult.model_validate(
        {
            "translation": translation,
            "grammar_points": [{"phrase": p, "concept": "c", "explanation": "e", "level": "A1"} for p in phrases],
            "vocabulary": [{"french": v, "english": "e", "level": "A1"} for v in vocabulary],
        }
    )


@pytest.mark.parametrize(
    ("phrase", "text"),
    [
        ("J'ai mangé", "Hier, j\u2019ai mangé."),  # case and curly apostrophe
        ("Ça va ?", "Salut ! Ça va\u00a0?"),  # non-breaking space before "?"
        ("« bonjour »", "Je dis bonjour."),
        ("eau", "Je bois de l'eau."),
    ],
)
def test_typography_is_not_a_misquote(phrase: str, text: str) -> None:
    assert appears_in(phrase, text)


@pytest.mark.parametrize(
    ("phrase", "text"),
    [
        ("a", "la table"),  # only part of a word
        ("ou", "Où vas-tu ?"),  # accents change the meaning
        ("ne ... jamais", "Elle ne lave jamais la vaisselle."),  # shortened, so not an exact quote
        ("", "Bonjour"),
    ],
)
def test_real_misquotes_are_caught(phrase: str, text: str) -> None:
    assert not appears_in(phrase, text)


def test_check_analysis() -> None:
    checks = check_analysis(
        make_result(
            "Je vais au marché et j'achète une pomme.",
            phrases=["Je vais", "je suis allé"],
            vocabulary=["le marché", "la pomme", "aller"],
        )
    )
    assert checks.misquoted_grammar_phrases == ["je suis allé"]
    assert checks.vocabulary_to_review == ["aller"]  # articles are ignored; dictionary forms need a person
    assert checks.grammar_count_ok is True
    assert checks.vocabulary_count_ok is False  # 3 items, the prompt asks for 4-10


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Passé composé", True),
        ("Présent du verbe être", True),
        ("Compound past (passé composé)", False),
        ("Avant de + infinitive", False),  # names the French words being taught
        ("Definite articles", False),
    ],
)
def test_has_french_label(label: str, expected: bool) -> None:
    assert has_french_label(label) is expected


@pytest.mark.parametrize(
    ("explanation", "expected"),
    [
        ("En français, on utilise avoir pour dire son âge. This means 20 years.", True),
        ("Du and de la are used for an unspecified amount of food.", False),
        ("Use « avant de » followed by an infinitive.", False),
    ],
)
def test_has_french_sentence(explanation: str, expected: bool) -> None:
    assert has_french_sentence(explanation) is expected


def test_every_passage_is_valid_app_input_with_a_unique_id() -> None:
    passages = load_passages("dev") + load_passages("test")
    assert len({p["id"] for p in passages}) == len(passages)
    for passage in passages:
        assert AnalyzeRequest(text=passage["text"]).text == passage["text"]


def test_success_and_failure_are_both_recorded(db_session: Session) -> None:
    settings = get_settings()
    failing = FakeLLM(error=LLMOutputValidationError("bad", input_tokens=10, output_tokens=5))
    rows: list[dict[str, Any]] = [
        evaluate_once(PASSAGE, 1, FakeLLM(), db_session, settings),  # type: ignore[arg-type]
        evaluate_once(PASSAGE, 2, failing, db_session, settings),  # type: ignore[arg-type]
    ]
    assert rows[0]["checks"]["misquoted_grammar_phrases"] == []
    assert rows[1]["error_type"] == "llm_invalid_output"
    assert rows[1]["checks"] is None

    summary = summarize(rows)
    assert (summary["runs"], summary["failed_runs"]) == (2, 1)
    assert (summary["input_tokens"], summary["output_tokens"]) == (130, 85)
    assert summary["estimated_cost_usd"] is None  # no prices configured in tests


def test_parallel_calls_keep_their_own_metrics(tmp_path: Path) -> None:
    class LengthLLM(FakeLLM):
        """Reports the passage length as input_tokens, so a mixed-up row is detectable."""

        def analyze(self, english_text: str) -> LLMAnalysis:
            time.sleep(0.02)  # makes the calls overlap
            return LLMAnalysis(result=make_result("Bonjour", [], []), input_tokens=len(english_text), output_tokens=1)

    engine = create_engine(f"sqlite:///{tmp_path / 'eval.db'}")
    Base.metadata.create_all(engine)
    passages = load_passages("dev")

    rows = list(evaluate_all(passages, 2, LengthLLM(), sessionmaker(engine), get_settings()))  # type: ignore[arg-type]
    engine.dispose()

    assert [r["passage_id"] for r in rows] == [p["id"] for p in passages] * 2
    assert [r["input_tokens"] for r in rows] == [len(r["english"]) for r in rows]
    assert len({r["model_run_id"] for r in rows}) == len(rows)


def test_violation_rates_combine_repeats_per_passage() -> None:
    def row(passage_id: str, phrases: list[str]) -> dict[str, Any]:
        return {"passage_id": passage_id, "output": make_result("Je vais au marché.", phrases, []).model_dump()}

    rows = [
        row("a", ["Je vais"]),
        row("a", ["Je vais", "au marché", "je suis allé"]),  # the last one is misquoted
        row("no_grammar", []),
        {"passage_id": "failed", "output": None},
    ]
    assert violation_rates(rows) == {"a": 0.25, "no_grammar": None, "failed": None}


def test_bootstrap_interval() -> None:
    assert bootstrap_interval([-0.5] * 10) == (-0.5, -0.5)
    low, high = bootstrap_interval([-1.0, 0.0] * 5)
    assert -1.0 < low < -0.5 < high < 0.0
