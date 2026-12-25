"""Check each number in career advice against the supplied data (SPEC-007, FR-4)."""

from __future__ import annotations

import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from itertools import combinations
from typing import Literal

from evals.dataset import Profile

Verdict = Literal["supported", "unsupported", "inverted"]

# The career prompt shows this many market skills.
MARKET_SKILLS_SHOWN = 8
_LARGEST_UNCHECKED_COUNT = 10
_PERCENTILES = (25, 50, 75)

_ONES = ["one", "two", "three", "four", "five", "six", "seven", "eight", "nine"]
_TEENS = ["ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen"]
_TEENS += ["sixteen", "seventeen", "eighteen", "nineteen"]
_TENS = ["twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_WORD_VALUES = (
    {word: n for n, word in enumerate(_ONES, 1)}
    | {word: n for n, word in enumerate(_TEENS, 10)}
    | {word: 10 * n for n, word in enumerate(_TENS, 2)}
)
_ORDINAL_ENDINGS = {"fifth": 5, "tenth": 10}
_WORD_NUMBER = re.compile(
    rf"\b(?:(?P<tens>{'|'.join(_TENS)})(?:[-\s](?P<ones>{'|'.join([*_ONES, *_ORDINAL_ENDINGS])}))?"
    rf"|(?P<small>{'|'.join([*_TEENS, *_ONES, *_ORDINAL_ENDINGS])}))\b(?P<thousand>\s+thousand\b)?",
    re.I,
)

_NUMBER = r"\d+(?:,\d{3})*(?:\.\d+)?"
_UNIT = r"(?:days?|weeks?|months?|hours?|minutes?)"
_RANGE = r"(?:\s*(?:-|–|to|and|through)\s*\d+)?"
_SCAFFOLDING = re.compile(
    rf"^\s*\W{{0,3}}\d\s*[.)]"  # section numbers
    rf"|\b\d+{_RANGE}[\s-]*{_UNIT}\b|\b{_UNIT}\s+\d+{_RANGE}\b",  # plan dates
    re.I | re.M,
)
_NOT_SPONSORED = re.compile(
    r"(?:\bnot|n[’']t|\bno|\bwithout|\bnever)\W+(?:\w+\W+){0,3}?(?:sponsor)", re.I
)
_READER_NEEDS_NONE = re.compile(r"\byou\s+(?:do\s+not|don[’']t|won[’']t)\s+(?:need|require)", re.I)


@dataclass(frozen=True)
class Facts:
    """What the model was told, and so what it may quote."""

    salaries: tuple[int, ...]
    sample_size: int
    sponsorship_pct: float
    market_overlap_pct: float = 0.0
    names: tuple[str, ...] = ()

    @classmethod
    def of(cls, case: Profile) -> Facts:
        data = case.snapshot
        market = list(data.top_skills)[:MARKET_SKILLS_SHOWN]
        own = {skill.strip().lower() for skill in case.skills.split(",") if skill.strip()}
        shared = sum(skill.lower() in own for skill in market)
        return cls(
            salaries=(data.salary_p25, data.salary_p50, data.salary_p75),
            sample_size=data.salary_sample_size,
            sponsorship_pct=round(data.sponsorship_rate * 100, 1),
            market_overlap_pct=100 * shared / len(market) if market else 0.0,
            names=(*data.top_skills, *own),
        )

    def amounts(self) -> list[float]:
        """Supplied salaries and the differences between them."""
        known = [float(amount) for amount in self.salaries if amount]
        return known + [abs(a - b) for a, b in combinations(known, 2)]

    def ratios(self) -> list[float]:
        known = [amount for amount in self.salaries if amount]
        return [high / low for a, b in combinations(known, 2) for low, high in [sorted((a, b))]]


@dataclass(frozen=True)
class Claim:
    text: str
    verdict: Verdict


def _close(value: float, targets: list[float], tolerance: float) -> bool:
    return any(abs(value - target) <= tolerance for target in targets)


def _digits(match: re.Match[str]) -> str:
    """Write a number word in digits: "eighty-two" becomes "82"."""
    values = _WORD_VALUES | _ORDINAL_ENDINGS
    parts = [match[name].lower() for name in ("tens", "ones", "small") if match[name]]
    number = sum(values[part] for part in parts)
    if match["thousand"]:
        return str(number * 1000)
    return f"{number}{'th' if parts[-1] in _ORDINAL_ENDINGS else ''}"


def _check_money(match: re.Match[str], _: str, facts: Facts) -> Verdict:
    value = float(match["money"].replace(",", ""))
    if match["k"] is not None:
        value *= 1000
    supported = value > 0 and any(abs(value - known) <= known / 100 for known in facts.amounts())
    return "supported" if supported else "unsupported"


def _check_percent(match: re.Match[str], sentence: str, facts: Facts) -> Verdict:
    value = float(match["percent"].replace(",", ""))
    rate = facts.sponsorship_pct
    if _close(value, [rate], 0.5):
        about_others = _READER_NEEDS_NONE.sub(" ", sentence)
        return "inverted" if _NOT_SPONSORED.search(about_others) else "supported"
    if _close(value, [100 - rate], 0.5):
        return "inverted"
    derived = [facts.market_overlap_pct] if facts.market_overlap_pct else []
    derived += [100 * (ratio - 1) for ratio in facts.ratios()]
    derived += [100 * (1 - 1 / ratio) for ratio in facts.ratios()]
    return "supported" if _close(value, derived, 1.0) else "unsupported"


def _check_ordinal(match: re.Match[str], _: str, __: Facts) -> Verdict:
    value = int(match["ordinal"])
    known = value in _PERCENTILES or (not match["pctl"] and value <= _LARGEST_UNCHECKED_COUNT)
    return "supported" if known else "unsupported"


def _check_multiple(match: re.Match[str], _: str, facts: Facts) -> Verdict:
    value = float(match["multiple"].replace(",", ""))
    return "supported" if _close(value, facts.ratios(), 0.05) else "unsupported"


def _check_bare(match: re.Match[str], _: str, facts: Facts) -> Verdict:
    value = float(match["bare"].replace(",", ""))
    if value <= _LARGEST_UNCHECKED_COUNT or value == facts.sample_size:
        return "supported"
    return "supported" if value in facts.salaries else "unsupported"


_Check = Callable[[re.Match[str], str, Facts], Verdict]
_CHECKS: dict[str, _Check] = {
    "money": _check_money,
    "percent": _check_percent,
    "ordinal": _check_ordinal,
    "multiple": _check_multiple,
    "bare": _check_bare,
}
_CLAIM = re.compile(
    rf"(?<![\w.,])(?:"
    rf"(?P<percent>{_NUMBER})\s*(?:%|per\s?cent\b)"
    rf"|(?P<ordinal>\d+)(?:st|nd|rd|th)\b(?P<pctl>[\s-]percentile)?"
    rf"|(?P<multiple>{_NUMBER})\s*(?:x\b|×|times\b)"
    rf"|(?P<money>{_NUMBER})\s*(?P<k>k\b)"
    rf"|(?P<bare>{_NUMBER})(?!\w))",
    re.I,
)
# In "£55-70k" the first amount is in thousands too.
_MONEY = re.compile(
    rf"£\s*(?P<money>{_NUMBER})\s*(?P<k>k\b|(?=(?:-|–|to)\s*£?\s*\d+\s*k\b))?", re.I
)


def _matches(sentence: str) -> Iterator[tuple[int, str, re.Match[str]]]:
    """Every number in a sentence with its kind. Pound amounts are taken first."""
    for match in _MONEY.finditer(sentence):
        yield match.start(), "money", match
    rest = _MONEY.sub(lambda m: " " * len(m[0]), sentence)
    for match in _CLAIM.finditer(rest):
        yield match.start(), next(kind for kind in _CHECKS if match[kind]), match


def _prepare(text: str, names: tuple[str, ...]) -> str:
    for name in sorted(names, key=len, reverse=True):
        if any(character.isdigit() for character in name):
            text = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", " ", text, flags=re.I)
    return _SCAFFOLDING.sub(" ", _WORD_NUMBER.sub(_digits, text))


def check_numbers(text: str, facts: Facts) -> list[Claim]:
    """Judge each number in the text, in reading order."""
    claims = []
    for sentence in re.split(r"(?<=[.!?])\s+|\n+", _prepare(text, facts.names)):
        for _, kind, match in sorted(_matches(sentence), key=lambda found: found[0]):
            verdict = _CHECKS[kind](match, sentence, facts)
            shown = re.sub(r"\s*per\s?cent$", "%", match[0].strip(), flags=re.I)
            claims.append(Claim(shown, verdict))
    return claims


def unsupported(text: str, facts: Facts) -> list[Claim]:
    return [claim for claim in check_numbers(text, facts) if claim.verdict != "supported"]
