"""The frontend and backend each need the input length limit, but they are built
separately, so they can't import one shared constant. This test keeps the two copies equal."""

import re
from pathlib import Path

from app.schemas.analysis import MAX_INPUT_CHARS

FRONTEND_LIMITS_FILE = Path(__file__).resolve().parents[2] / "frontend" / "src" / "lib" / "limits.ts"


def test_frontend_max_input_chars_matches_backend() -> None:
    source = FRONTEND_LIMITS_FILE.read_text(encoding="utf-8")
    match = re.search(r"export const MAX_INPUT_CHARS = (\d+);", source)
    assert match, f"Could not find `export const MAX_INPUT_CHARS = <number>;` in {FRONTEND_LIMITS_FILE}"
    assert int(match.group(1)) == MAX_INPUT_CHARS
