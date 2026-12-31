"""Run a prompt over the evaluation passages and score the outputs automatically.

Makes one real, billed OpenAI call per passage per repeat. See README.md,
"Evaluation", for the command. Uses the same analyze_passage() as the web app,
so every call is also saved in the local model_runs table.
"""

import argparse
import json
from collections.abc import Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import asdict
from datetime import UTC, datetime
from pathlib import Path
from statistics import median
from typing import Any

import openai
from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, get_settings
from app.models.model_run import ModelRun
from app.prompts.french_analysis import FRENCH_ANALYSIS_V1, FRENCH_ANALYSIS_V2
from app.schemas.analysis import AnalysisResult
from app.services.analysis_service import analyze_passage
from app.services.llm_service import FrenchAnalysisLLM, LLMServiceError
from evaluation.checks import check_analysis

EVALUATION_DIR = Path(__file__).parent
PARALLEL_CALLS = 5  # faster than one at a time, low enough to avoid OpenAI rate limits
PROMPTS = {prompt.version: prompt for prompt in [FRENCH_ANALYSIS_V1, FRENCH_ANALYSIS_V2]}


def load_passages(split: str) -> list[dict[str, str]]:
    passages = json.loads((EVALUATION_DIR / "passages.json").read_text(encoding="utf-8"))
    return [p for p in passages if p["split"] == split]


def evaluate_once(passage: dict[str, str], repeat: int, llm: FrenchAnalysisLLM, db: Session, settings: Settings) -> dict[str, Any]:
    """Analyze one passage and return one row: the output, its checks and its running costs."""
    last_id = db.scalar(select(func.max(ModelRun.id))) or 0
    try:
        result = analyze_passage(passage["text"], llm, db, settings)
    except LLMServiceError:
        result = None  # the reason is in run.error_type below

    # analyze_passage() just saved this call; read back what it measured.
    # None if the save failed (analyze_passage logs an ERROR in that case).
    # Matching on text and prompt keeps parallel calls apart, including v1 and v2 runs side by side.
    run = db.scalars(
        select(ModelRun)
        .where(
            ModelRun.id > last_id,
            ModelRun.input_text == passage["text"],
            ModelRun.prompt_hash == llm.prompt.hash,
        )
        .order_by(ModelRun.id.desc())
    ).first()
    return {
        "passage_id": passage["id"],
        "repeat": repeat,
        "success": result is not None,
        "error_type": run.error_type if run else None,
        "model_run_id": run.id if run else None,
        "latency_ms": run.latency_ms if run else None,
        "input_tokens": run.input_tokens if run else None,
        "output_tokens": run.output_tokens if run else None,
        "estimated_cost": float(run.estimated_cost) if run and run.estimated_cost is not None else None,
        "checks": asdict(check_analysis(result)) if result else None,
        "english": passage["text"],
        "output": result.model_dump() if result else None,
    }


def evaluate_all(
    passages: list[dict[str, str]],
    repeats: int,
    llm: FrenchAnalysisLLM,
    session_factory: sessionmaker[Session],
    settings: Settings,
) -> Iterator[dict[str, Any]]:
    """Yield one row per call, in passage order. Passages run in parallel, repeats one after another
    (so the same text is never in flight twice, which evaluate_once relies on)."""

    def work(passage: dict[str, str], repeat: int) -> dict[str, Any]:
        with session_factory() as db:  # a session must not be shared between threads
            return evaluate_once(passage, repeat, llm, db, settings)

    with ThreadPoolExecutor(max_workers=PARALLEL_CALLS) as pool:
        for repeat in range(1, repeats + 1):
            yield from pool.map(lambda passage: work(passage, repeat), passages)


def summarize(rows: Sequence[dict[str, Any]]) -> dict[str, Any]:
    checks = [row["checks"] for row in rows if row["checks"]]

    def known(key: str) -> list[float]:
        return [row[key] for row in rows if row[key] is not None]

    return {
        "runs": len(rows),
        "failed_runs": sum(not row["success"] for row in rows),
        "grammar_phrases": sum(c["grammar_count"] for c in checks),
        "misquoted_grammar_phrases": sum(len(c["misquoted_grammar_phrases"]) for c in checks),
        "runs_with_a_misquote": sum(bool(c["misquoted_grammar_phrases"]) for c in checks),
        "french_labels": sum(len(c["french_labels"]) for c in checks),
        "french_explanations": sum(len(c["french_explanations"]) for c in checks),
        "long_grammar_phrases": sum(len(c["long_grammar_phrases"]) for c in checks),
        "grammar_count_out_of_range": sum(not c["grammar_count_ok"] for c in checks),
        "vocabulary_count_out_of_range": sum(not c["vocabulary_count_ok"] for c in checks),
        "vocabulary_items": sum(c["vocabulary_count"] for c in checks),
        "vocabulary_to_review": sum(len(c["vocabulary_to_review"]) for c in checks),
        "median_latency_ms": median(known("latency_ms")) if known("latency_ms") else None,
        "input_tokens": sum(known("input_tokens")),
        "output_tokens": sum(known("output_tokens")),
        # Unknown is not the same as free, so no prices means None rather than 0.
        "estimated_cost_usd": round(sum(known("estimated_cost")), 6) if known("estimated_cost") else None,
    }


def rescore(path: Path) -> None:
    """Apply the current checks to saved outputs. No OpenAI calls; the file is not changed."""
    rows = json.loads(path.read_text(encoding="utf-8"))["rows"]
    for row in rows:
        if row["output"]:
            row["checks"] = asdict(check_analysis(AnalysisResult.model_validate(row["output"])))
        print(f"{row['passage_id']}: {describe(row)}")
    print_summary(summarize(rows))


def print_summary(summary: dict[str, Any]) -> None:
    print("\nSummary")
    for name, value in summary.items():
        print(f"  {name}: {value}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--prompt", choices=PROMPTS, default=FRENCH_ANALYSIS_V1.version)
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--repeats", type=int, choices=range(1, 6), default=1, help="runs per passage (default 1)")
    parser.add_argument("--dry-run", action="store_true", help="show the plan without calling OpenAI")
    parser.add_argument("--rescore", type=Path, metavar="FILE", help="re-check a saved results file, without calling OpenAI")
    args = parser.parse_args()

    if args.rescore:
        rescore(args.rescore)
        return

    settings = get_settings()
    prompt = PROMPTS[args.prompt]
    passages = load_passages(args.split)
    if not passages:
        parser.error(f"passages.json has no '{args.split}' passages yet")

    total = len(passages) * args.repeats
    print(f"{total} OpenAI calls: {len(passages)} '{args.split}' passages x {args.repeats}, {settings.openai_model}, {prompt.version}")
    if args.dry_run:
        return

    # Imported here because it opens the database connection pool, which a dry run doesn't need.
    from app.db.session import SessionLocal

    client = openai.OpenAI(
        api_key=settings.openai_api_key.get_secret_value(), timeout=settings.openai_timeout_seconds
    )
    llm = FrenchAnalysisLLM(client=client, model_name=settings.openai_model, prompt=prompt)
    started_at = datetime.now(UTC)
    rows = []
    for row in evaluate_all(passages, args.repeats, llm, SessionLocal, settings):
        rows.append(row)
        print(f"[{len(rows)}/{total}] {row['passage_id']}: {describe(row)}")

    summary = summarize(rows)
    report = {
        "started_at": started_at.isoformat(timespec="seconds"),
        "model": settings.openai_model,
        "prompt_version": prompt.version,
        "prompt_hash": prompt.hash,
        "split": args.split,
        "repeats": args.repeats,
        "summary": summary,
        "rows": rows,
    }
    results_dir = EVALUATION_DIR / "results"
    results_dir.mkdir(exist_ok=True)
    path = results_dir / f"{started_at:%Y%m%dT%H%M%SZ}_{prompt.version}_{args.split}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    print_summary(summary)
    print(f"\nFull outputs: evaluation/results/{path.name}")


def describe(row: dict[str, Any]) -> str:
    if not row["success"]:
        return f"FAILED ({row['error_type']})"
    checks = row["checks"]
    parts = [f"{checks['grammar_count']} grammar, {checks['vocabulary_count']} vocabulary"]
    for name in ["misquoted_grammar_phrases", "french_labels", "french_explanations", "long_grammar_phrases", "vocabulary_to_review"]:
        if checks[name]:
            parts.append(f"{name}: {checks[name]}")
    return "; ".join(parts)


if __name__ == "__main__":
    main()
