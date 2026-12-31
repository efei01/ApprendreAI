import dataclasses

from app.prompts.french_analysis import CURRENT_PROMPT, FRENCH_ANALYSIS_V1, FRENCH_ANALYSIS_V2
from app.prompts.prompt import Prompt


def test_build_user_input_wraps_text() -> None:
    assert FRENCH_ANALYSIS_V1.build_user_input("Hello {there}.") == 'English passage:\n"""\nHello {there}.\n"""'


def test_hash_is_stable_sha256_hex() -> None:
    copy = Prompt(FRENCH_ANALYSIS_V1.version, FRENCH_ANALYSIS_V1.instructions, FRENCH_ANALYSIS_V1.user_template)
    assert copy.hash == FRENCH_ANALYSIS_V1.hash
    assert len(FRENCH_ANALYSIS_V1.hash) == 64


def test_hash_changes_when_text_changes_even_if_version_does_not() -> None:
    edited = dataclasses.replace(FRENCH_ANALYSIS_V1, instructions=FRENCH_ANALYSIS_V1.instructions + " Be brief.")
    assert edited.version == FRENCH_ANALYSIS_V1.version
    assert edited.hash != FRENCH_ANALYSIS_V1.hash


def test_hash_ignores_version_label() -> None:
    relabeled = dataclasses.replace(FRENCH_ANALYSIS_V1, version="french_analysis_v99")
    assert relabeled.hash == FRENCH_ANALYSIS_V1.hash


def test_app_uses_v1() -> None:
    assert CURRENT_PROMPT is FRENCH_ANALYSIS_V2
