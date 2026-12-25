"""
Skill names that are also ordinary words, first names or footer links (SPEC-007).

"Contact Ray", "rest assured" and "follow us on GitHub" name no skill. Such a word
counts only in its usual spelling, and only next to another skill or after words
like "experience with".
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

_REACH = 60  # characters between the word and the skill or cue that supports it
_ANY = frozenset[str]()

# Word in lower case: the spellings that can be the skill. _ANY allows all of them.
_USUAL_SPELLINGS: dict[str, frozenset[str]] = {
    "albert": frozenset({"ALBERT"}),
    "sam": frozenset({"SAM"}),
    **{
        word.lower(): frozenset({word})
        for word in (
            "Airflow", "Bedrock", "Chroma", "Claude", "Dagster", "Elastic", "Excel", "Feast",
            "Flask", "Gemini", "Helm", "Julia", "Lambda", "Looker", "Mistral", "Prefect", "Prophet",
            "Ray", "Rust", "Shiny", "Spark", "Stan", "Swift", "Whisper",
        )
    },
    "jax": frozenset({"JAX", "Jax"}),
    **dict.fromkeys(("bash", "caret", "containers", "flax", "github", "gitlab", "haiku"), _ANY),
}  # fmt: skip
# "REST" stands for the skill wherever it is written, "rest" never does.
_ONLY_IN_CAPITALS = frozenset({"rest"})
_CUE = re.compile(
    r"\b(?:experienced?|knowledge|proficien\w+|expertise|skill(?:s|ed)?|familiar\w*|hands-on|"
    r"stack|tools|using)\b",
    re.I,
)


class Match(NamedTuple):
    skill: str
    start: int
    end: int


def _is_plausible(word: str) -> bool:
    if word.lower() in _ONLY_IN_CAPITALS:
        return word.isupper()
    spellings = _USUAL_SPELLINGS.get(word.lower(), _ANY)
    return not spellings or word in spellings


def is_ordinary_word(term: str) -> bool:
    """Whether the term alone, out of its sentence, says nothing about a skill."""
    return term.lower() in _USUAL_SPELLINGS or term.lower() in _ONLY_IN_CAPITALS


def without_ordinary_words(text: str, matches: Sequence[Match]) -> list[Match]:
    """The matches that name a skill, in the order given."""
    plausible = [m for m in matches if _is_plausible(text[m.start : m.end])]
    certain = [m for m in plausible if text[m.start : m.end].lower() not in _USUAL_SPELLINGS]

    def is_supported(match: Match) -> bool:
        if _CUE.search(text[max(0, match.start - _REACH) : match.start]):
            return True
        return any(
            other.start - match.end <= _REACH and match.start - other.end <= _REACH
            for other in certain
        )

    return [m for m in plausible if m in certain or is_supported(m)]
