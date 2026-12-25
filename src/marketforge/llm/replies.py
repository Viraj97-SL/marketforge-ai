"""
MarketForge AI — strict reading of JSON replies from a model.

A reply either has exactly the expected types and ranges, or it is None. Callers
must treat None as "no answer": never as a pass, and never as something to cache.
"""

from __future__ import annotations

import re
from typing import Annotated, TypeVar

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

T = TypeVar("T")

_FENCED = re.compile(r"```(?:json)?\s*(.*?)\s*```", re.S)

Text = Annotated[str, Field(max_length=500)]
Score = Annotated[float, Field(ge=0, le=10, allow_inf_nan=False)]
Share = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class _Reply(BaseModel):
    """Types are not converted: "8" is not a score and 1 is not true."""

    model_config = ConfigDict(strict=True, frozen=True)


class ReportScores(_Reply):
    factual_accuracy: Score
    no_superlatives_without_data: Score
    reading_grade_approx_11: Score
    actionability: Score
    no_repetition: Score
    appropriate_length_300_to_600: Score
    no_hallucinated_companies: Score
    positive_tone_balance: Score


class ReportEvaluation(_Reply):
    """Reply to the report quality check."""

    scores: ReportScores
    overall: Score
    corrections: list[Text] = Field(default_factory=list, max_length=50)


class OutputEvaluation(_Reply):
    """Reply to the check of another agent's output."""

    overall: Score
    issues: list[Text] = Field(default_factory=list, max_length=50)


class PaperCard(_Reply):
    """Summary of one research paper."""

    core_technique: Annotated[str, Field(min_length=1, max_length=200)]
    novelty_claim: Text
    practical_applicability_score: Share
    requires_specialised_hardware: bool
    uk_market_relevance: Share


def parse_reply(raw: str, shape: type[T]) -> T | None:
    """The reply as `shape`, or None when it does not match. A Markdown fence is allowed."""
    text = raw.strip()
    if fenced := _FENCED.fullmatch(text):
        text = fenced.group(1)
    try:
        return TypeAdapter(shape).validate_json(text, strict=True)
    except ValidationError:
        return None


def _found_in(name: str, offered: list[str]) -> str | None:
    """`name` as an offered term spells it: the whole term, or whole words inside it."""
    words = r"\s+".join(re.escape(word) for word in name.split())
    if not words:
        return None
    whole = re.compile(words, re.I)
    if exact := next((term for term in offered if whole.fullmatch(term.strip())), None):
        return exact
    # "C" is not in "C++" and "Node" is not in "Node.js"
    inside = re.compile(rf"(?<![\w+#.]){words}(?![\w+#]|\.\w)", re.I)
    return next((found[0] for term in offered if (found := inside.search(term))), None)


def chosen_from(names: list[str] | None, offered: list[str]) -> list[str] | None:
    """
    The offered terms that a reply picked, or None if it picked none of them.

    A model may shorten "experience with AWS" to "AWS". Names that were not offered
    are dropped, so a reply cannot introduce text of its own. The result has the
    offered spelling. An empty reply is an answer: none of the terms is a skill.
    """
    if names is None:
        return None
    picked = [term for name in names if (term := _found_in(name, offered)) is not None]
    if names and not picked:
        return None
    return list(dict.fromkeys(picked))
