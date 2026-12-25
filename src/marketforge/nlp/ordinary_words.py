"""
Skill names that are also ordinary words, first names or footer links (SPEC-007).

"Contact Ray", "rest assured" and "follow us on GitHub" name no skill. Such a word
counts only in its usual spelling, and only with some support: another skill nearby,
or words like "experience with" before it or "developer" after it. A tool that is
nobody's name needs no support in the middle of a sentence, where only its capital
letter explains it.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import NamedTuple

_REACH = 60  # characters between the word and the skill or cue that supports it

_TOOLS = (
    "Airflow", "Bedrock", "Chroma", "Dagster", "Elastic", "Excel", "Flask", "Haystack", "Helm",
    "Iceberg", "Lambda", "Looker", "Prefect", "React", "Rust", "Spark",
)  # fmt: skip
_ALSO_NAMES = (
    "Cassandra", "Claude", "Feast", "Gemini", "Julia", "Mistral", "Prophet", "Ray", "Shiny",
    "Stan", "Swift", "Whisper",
)  # fmt: skip

# Word in lower case: the spellings that can be the skill. An empty set allows all.
_USUAL_SPELLINGS: dict[str, frozenset[str]] = {
    **{word.lower(): frozenset({word}) for word in (*_TOOLS, *_ALSO_NAMES)},
    "albert": frozenset({"ALBERT"}),
    "jax": frozenset({"JAX", "Jax"}),
    "sam": frozenset({"SAM"}),
    **dict.fromkeys(
        ("bash", "caret", "containers", "flax", "github", "gitlab", "haiku"), frozenset[str]()
    ),
}
# "REST" stands for the skill wherever it is written, "rest" never does.
_ONLY_IN_CAPITALS = frozenset({"rest"})
_CUE_BEFORE = re.compile(
    r"\b(?:experienced?|knowledge|proficien\w+|expertise|skill(?:s|ed)?|familiar\w*|hands-on|"
    r"strong|advanced|stack|tools|using)\b",
    re.I,
)
_CUE_AFTER = re.compile(
    r"\s+(?:skills|developers?|engineers?|experience|charts?|clusters?|pipelines?|"
    r"required|essential|desirable|preferred)\b",
    re.I,
)
_STARTS_A_SENTENCE = re.compile(r"(?:^|[.!?:|\n\u2022*-])\s*$")


class Match(NamedTuple):
    skill: str
    start: int
    end: int


def _is_plausible(word: str) -> bool:
    if word.lower() in _ONLY_IN_CAPITALS:
        return word.isupper()
    spellings = _USUAL_SPELLINGS.get(word.lower())
    return not spellings or word in spellings


def is_ordinary_word(term: str) -> bool:
    """Whether the term alone, out of its sentence, says nothing about a skill."""
    return term.lower() in _USUAL_SPELLINGS or term.lower() in _ONLY_IN_CAPITALS


def without_ordinary_words(text: str, matches: Sequence[Match]) -> list[Match]:
    """The matches that name a skill, in the order given."""
    plausible = [m for m in matches if _is_plausible(text[m.start : m.end])]

    def counts(match: Match) -> bool:
        word, before = text[match.start : match.end], text[: match.start][-_REACH:]
        if word.lower() not in _USUAL_SPELLINGS:
            return True
        if word in _TOOLS and not _STARTS_A_SENTENCE.search(before):
            return True
        if _CUE_BEFORE.search(before) or _CUE_AFTER.match(text, match.end):
            return True
        return any(
            other.skill != match.skill
            and other.start - match.end <= _REACH
            and match.start - other.end <= _REACH
            for other in plausible
        )

    return [m for m in plausible if counts(m)]
