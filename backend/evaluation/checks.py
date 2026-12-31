"""Automatic checks on one AnalysisResult.

These only cover what code can judge reliably. They say nothing about whether
the French is correct or the explanations are good.
"""

import re
import unicodedata
from dataclasses import dataclass

from app.schemas.analysis import AnalysisResult, GrammarPoint

# The ranges the prompt asks for. It says "typically", so a count outside the range is
# a signal to look at, not always a mistake (e.g. for a one-line greeting).
GRAMMAR_COUNT_RANGE = (2, 5)
VOCABULARY_COUNT_RANGE = (4, 10)

# The v2 prompt asks for short quotes, "usually no more than 6 words".
LONG_PHRASE_WORDS = 6

LEADING_ARTICLE = re.compile(r"^(?:l'|de l'|(?:de la|le|la|les|un|une|des|du)\s+)")

# Rough language detection: enough to compare prompts, not proof about any single answer.
# French names of grammar concepts. French words being taught ("avant de") are not listed.
FRENCH_LABEL_WORDS = frozenset(
    "adjectif adjectifs adverbe adverbes avec composé composés conditionnel démonstratif "
    "exprimer futur féminin imparfait impératif infinitif masculin mots nom noms parler partitif partitifs passé "
    "pluriel possessif présent pronom pronominal pronominaux pronoms proche subjonctif verbe verbes".split()
)
# Common words that belong to only one of the two languages.
FRENCH_COMMON_WORDS = frozenset("avec ce cette dans des du elle en est et il la le les nous pour que qui se une vous".split())
ENGLISH_COMMON_WORDS = frozenset("a and are for here in is it means of that the this to use used when with you".split())


@dataclass(frozen=True)
class CheckResult:
    grammar_count: int
    vocabulary_count: int
    grammar_count_ok: bool
    vocabulary_count_ok: bool
    # Clear errors: the prompt demands an exact quote from the translation.
    misquoted_grammar_phrases: list[str]
    # Broken style rules: labels should be English (French term only in brackets), explanations
    # English throughout, quotes short.
    french_labels: list[str]
    french_explanations: list[str]
    long_grammar_phrases: list[str]
    # NOT necessarily errors: the schema allows dictionary forms ("aller" for "vais").
    # Listed so a person can review them.
    vocabulary_to_review: list[str]


def check_analysis(result: AnalysisResult) -> CheckResult:
    phrases = [point.phrase for point in result.grammar_points]
    vocabulary = [item.french for item in result.vocabulary]
    return CheckResult(
        grammar_count=len(phrases),
        vocabulary_count=len(vocabulary),
        grammar_count_ok=_in_range(len(phrases), GRAMMAR_COUNT_RANGE),
        vocabulary_count_ok=_in_range(len(vocabulary), VOCABULARY_COUNT_RANGE),
        misquoted_grammar_phrases=[p for p in phrases if not appears_in(p, result.translation)],
        french_labels=[point.concept for point in result.grammar_points if has_french_label(point.concept)],
        french_explanations=[
            point.explanation for point in result.grammar_points if has_french_sentence(point.explanation)
        ],
        long_grammar_phrases=[p for p in phrases if len(p.split()) > LONG_PHRASE_WORDS],
        vocabulary_to_review=[
            v for v in vocabulary if not appears_in(LEADING_ARTICLE.sub("", _normalize(v)), result.translation)
        ],
    )


def breaks_a_rule(point: GrammarPoint, translation: str) -> bool:
    """True if a grammar point breaks at least one rule: exact quote, short quote, English label, English explanation."""
    return (
        not appears_in(point.phrase, translation)
        or len(point.phrase.split()) > LONG_PHRASE_WORDS
        or has_french_label(point.concept)
        or has_french_sentence(point.explanation)
    )


def appears_in(phrase: str, text: str) -> bool:
    """True if `phrase` occurs in `text` as whole words, ignoring case and typography."""
    phrase = _normalize(phrase)
    if not phrase:
        return False
    # The lookarounds stop "a" from matching inside "la".
    return re.search(rf"(?<!\w){re.escape(phrase)}(?!\w)", _normalize(text)) is not None


def has_french_label(label: str) -> bool:
    """True for "Passé composé", False for "Compound past (passé composé)"."""
    outside_brackets = re.sub(r"\([^)]*\)", " ", label)
    return bool(_words(outside_brackets) & FRENCH_LABEL_WORDS)


def has_french_sentence(explanation: str) -> bool:
    """True if some sentence reads as French rather than as English that mentions French words."""
    for sentence in re.split(r"(?<=[.!?])\s+", explanation):
        words = _words(sentence)
        if len(words & FRENCH_COMMON_WORDS) >= 2 and not words & ENGLISH_COMMON_WORDS:
            return True
    return False


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", _normalize(text)))


def _normalize(text: str) -> str:
    """Remove differences a learner would not call a misquote. Accents are kept: they matter."""
    text = unicodedata.normalize("NFC", text).lower().replace("\u2019", "'")
    # split() also handles the non-breaking spaces French puts before ! ? : ;
    return " ".join(text.split()).strip(" .,;:!?\"«»“”")


def _in_range(count: int, allowed: tuple[int, int]) -> bool:
    return allowed[0] <= count <= allowed[1]
