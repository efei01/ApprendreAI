"""Compare two saved evaluation runs of the same passages. Makes no OpenAI calls.

Main measure: the share of grammar points that break at least one rule (see breaks_a_rule).
Repeats of one passage are not independent samples, so they are combined into one number
per passage first. The passage is then the unit of comparison (a paired design).
"""

import argparse
import json
import random
from collections import defaultdict
from pathlib import Path
from statistics import mean
from typing import Any

from app.schemas.analysis import AnalysisResult
from evaluation.checks import breaks_a_rule

BOOTSTRAP_SAMPLES = 10_000


def violation_rates(rows: list[dict[str, Any]]) -> dict[str, float | None]:
    """Per passage, over all repeats: grammar points breaking a rule / all grammar points.

    None if the passage never got a grammar point (e.g. a single-word input).
    """
    broken: dict[str, int] = defaultdict(int)
    total: dict[str, int] = defaultdict(int)
    for row in rows:
        passage = row["passage_id"]
        total[passage] += 0  # keep passages without grammar points visible
        if row["output"]:
            result = AnalysisResult.model_validate(row["output"])
            total[passage] += len(result.grammar_points)
            broken[passage] += sum(breaks_a_rule(point, result.translation) for point in result.grammar_points)
    return {passage: broken[passage] / count if count else None for passage, count in total.items()}


def bootstrap_interval(differences: list[float], seed: int = 0) -> tuple[float, float]:
    """95% percentile bootstrap interval for the mean, resampling passages.

    With about 10 passages this tends to be somewhat too narrow, so read it as approximate.
    """
    rng = random.Random(seed)
    means = sorted(mean(rng.choices(differences, k=len(differences))) for _ in range(BOOTSTRAP_SAMPLES))
    return means[round(0.025 * BOOTSTRAP_SAMPLES)], means[round(0.975 * BOOTSTRAP_SAMPLES) - 1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("before", type=Path)
    parser.add_argument("after", type=Path)
    args = parser.parse_args()
    before, after = (json.loads(path.read_text(encoding="utf-8")) for path in (args.before, args.after))
    before_rates, after_rates = violation_rates(before["rows"]), violation_rates(after["rows"])
    if before_rates.keys() != after_rates.keys():
        parser.error("the two files cover different passages")

    print(f"Before: {before['prompt_version']} ({before['prompt_hash'][:10]}), {before['model']}")
    print(f"After:  {after['prompt_version']} ({after['prompt_hash'][:10]}), {after['model']}")
    print("\nGrammar points breaking at least one rule")
    differences = []
    for passage, old in before_rates.items():
        new = after_rates[passage]
        if old is None or new is None:
            print(f"  {passage:24} left out: no grammar points in at least one version")
            continue
        differences.append(new - old)
        print(f"  {passage:24} {old:6.0%} -> {new:6.0%}")
    if not differences:
        parser.error("no passage has grammar points in both files")

    low, high = bootstrap_interval(differences)
    print(f"\nMean change: {mean(differences):+.0%} (95% interval {low:+.0%} to {high:+.0%}, {len(differences)} passages)")

    print("\nOther measures")
    for name, old_value in before["summary"].items():
        print(f"  {name}: {old_value} -> {after['summary'].get(name)}")


if __name__ == "__main__":
    main()
