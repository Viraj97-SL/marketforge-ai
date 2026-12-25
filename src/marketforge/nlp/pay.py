"""
The one rule that reads pay, for every source (SPEC-004 FR-11 to FR-13).

An advert mentions many sums. Each amount is judged by the words next to it, so
"Salary £60,000 plus £40 per day travel" gives £60,000, and "Competitive salary,
up to £25,000 relocation" gives nothing. When in doubt there is no reading: an
honest gap is better than a wrong figure. The currency comes from the amount.
"""

from __future__ import annotations

import html
import math
import re
from collections.abc import Iterator
from dataclasses import dataclass, replace
from typing import Any

from marketforge.models.job import RawJob
from marketforge.models.pay import Pay, PayBasis, SourcePay

MIN_PAY, MAX_PAY = 15_000, 500_000  # a year
_MAX_TEXT = 50_000
_BEFORE, _AFTER = 100, 60  # characters that can be about an amount
_MAX_GAP_WORDS = 12

# ── Amounts ───────────────────────────────────────────────────────────────────
_CODES = "GBP|USD|EUR|AUD|CAD|CHF"
_SIGN = rf"(?:(?:US|AU|A|CA|C|NZ|SG|S|HK)?\$|£|€|\b(?:{_CODES})\s?[£$€]?)"
_GROUPED = r"\d{1,3}(?:,\d{3})+(?:\.\d{1,2})?|\d{2,3} \d{3}(?! ?\d)"
_NUMBER = rf"(?:{_GROUPED}|\d+(?:\.\d+)?)"
_SCALE = r"(?:\s?(?:k|mn|m|bn|million|billion|thousand)\b)"
_TO = r"\s?(?:-|–|—|−|\bto\b)\s?"
# Without a sign the second number must look like pay: "£60,000 - 25 days holiday".
_BARE_END = rf"(?:(?:{_GROUPED}|\d{{5,6}})(?![\d,]){_SCALE}?|\d+(?:\.\d+)?\s?k\b)"
_AMOUNT = re.compile(
    rf"(?P<sign>{_SIGN})\s?(?P<low>{_NUMBER}{_SCALE}?)"
    rf"(?:{_TO}(?P<high>{_SIGN}\s?{_NUMBER}{_SCALE}?|{_BARE_END}))?"
    rf"(?P<plus>\s?\+(?!\s))?(?:\s?(?P<code>{_CODES})\b)?"
    rf"|\b(?P<low2>{_NUMBER}{_SCALE}?)(?:{_TO}(?P<high2>{_BARE_END}))?\s?(?P<code2>{_CODES})\b",
    re.I,
)
_SIGNS = {
    "£": "GBP",
    "€": "EUR",
    "$": "USD",
    "US$": "USD",
    "A$": "AUD",
    "AU$": "AUD",
    "C$": "CAD",
    "CA$": "CAD",
    "NZ$": "NZD",
    "S$": "SGD",
    "SG$": "SGD",
    "HK$": "HKD",
}
_THOUSANDS = {"": 1, "k": 1_000, "thousand": 1_000}  # any other scale is not pay

# ── The words next to an amount ───────────────────────────────────────────────
_LABEL = re.compile(
    r"\b(?:salary|salaries|compensation|remuneration|pay"
    r"|(?<!customer )(?<!client )(?<!user )base)\b(?! ?(?:sacrifice|review|threshold))",
    re.I,
)
# Between a label and its amount, these words change nothing.
_LINKS = frozenset(
    re.findall(
        r"\S+",
        "range band banding package salary pay is of at up to from circa around between"
        " approximately starting in the region offered will be a an basic annual gross guide"
        " : - – — ( £",
    )
)
_BREAKS = re.compile(r"\b(?:we|our|you|who|that|won|plus|sacrifice)\b|\+", re.I)
_JOINS = re.compile(r"\b(?:and|with)\b", re.I)
_OTHER_SUM = re.compile(
    r"\b(?:budgets?|allowances?|stipend|bonus(?:es)?|commission|cover(?:age)?|insurance|assurance"
    r"|relocation|referral|grants?|fund(?:s|ed|ing)?|sign(?:ing)?[- ]on|signing|joining|pension"
    r"|equity|shares|stock|options|rsus?|vouchers?|credits?|expenses|contributions?|threshold"
    r"|visas?|revenue|turnover|arr|invest\w*|sav(?:e|es|ed|ing|ings)|raised?|raising|won|worth"
    r"|valued|backed|prizes?|scholarships?|ote|on[- ]target|towards|to spend)\b",
    re.I,
)
_YEARLY = re.compile(
    r"\s?\(?\s?(?:gross )?(?:(?:per|a|/|each) ?(?:annum|year|yr)\b|pa\b|annual(?:ly)?\b|yearly\b"
    r"|doe\b|base\b|basic\b|salary\b|(?:dependent|depending) on)",
    re.I,
)
_NOT_YEARLY = re.compile(
    r"\s?\(?\s?(?:(?:per|an?|each|p?/|p) ?(?:day|hour|hr|week|month|d|h)\b"
    r"|(?:daily|hourly|weekly|monthly|pcm|pw|pd|ph|ote)\b)",
    re.I,
)
_RATE_LABEL = re.compile(r"\b(?:day|daily|hourly|weekly|monthly) rate\b", re.I)
_SENTENCE_END = re.compile(r"[!?;•|\n]|\.\s")
_NEXT_ITEM = re.compile(r"[!?;•|\n,+(]|\.\s|\b(?:plus|and|with|or|including)\b", re.I)
_ONLY_TOP = re.compile(r"\b(?:up ?to|max(?:imum)?(?: of)?)\s*$", re.I)
_ONLY_BOTTOM = re.compile(r"\b(?:from|at least|min(?:imum)?(?: of)?|over|starting at)\s*$", re.I)


@dataclass(frozen=True)
class _Amount:
    low: float
    high: float
    currency: str
    single: bool
    plus: bool
    start: int
    end: int


def _tidy(text: str) -> str:
    """Plain text with real line breaks, and without the full stops of abbreviations."""
    text = html.unescape(html.unescape(text[:_MAX_TEXT])).replace("\r", "\n")
    text = re.sub(r"<(?:br|/p|/li|/div|/tr|/h\d)\b[^<>]{0,50}>", "\n", text, flags=re.I)
    text = re.sub(r"<[^<>]{0,300}>", " ", text)
    text = re.sub(r"[ \t\xa0\u2009\u202f]+", " ", text)
    text = re.sub(r"\b(?:c|ca|approx)\. ?(?=[£$€\d])", "circa ", text, flags=re.I)
    text = re.sub(r"\bp\. ?a\b\.?", "per annum", text, flags=re.I)
    text = re.sub(
        r"\bbetween (?=[£$€])([£$€] ?[\d,.]{1,12} ?k?) and (?=[£$€\d])", r"\1 to ", text, flags=re.I
    )
    # A heading on its own line belongs to the amount below it.
    heading = (
        r"^\W{0,5}((?:annual |base |basic )?(?:salary|compensation|pay)(?: \w{1,10})?) ?:?\s*\n"
    )
    return re.sub(heading, r"\n\1: ", text, flags=re.I | re.M)


def _value(written: str) -> tuple[float, str]:
    """The number and its scale, for example (60.0, "k")."""
    match = re.search(rf"({_NUMBER})\s?([a-z]*)\s*$", written, re.I)
    if match is None:  # pragma: no cover - the pattern above has already matched
        raise ValueError(written)
    return float(re.sub(r"[, ]", "", match[1])), match[2].lower()


def _amount(match: re.Match[str]) -> _Amount | None:
    low, low_scale = _value(match["low"] or match["low2"])
    written_high = match["high"] or match["high2"]
    high, high_scale = _value(written_high) if written_high else (low, low_scale)
    # "£60-75k" and "£60k - £75" mean thousands at both ends.
    if low < 1000 and not low_scale and high_scale == "k":
        low_scale = "k"
    if high < 1000 and not high_scale and low_scale == "k":
        high_scale = "k"
    if low_scale not in _THOUSANDS or high_scale not in _THOUSANDS:
        return None
    sign = re.sub(r"\s", "", match["sign"] or "").upper()
    code = (match["code"] or match["code2"] or sign[:3]).upper()
    return _Amount(
        low=low * _THOUSANDS[low_scale],
        high=high * _THOUSANDS[high_scale],
        currency=code if code in _CODES.split("|") else _SIGNS[sign],
        single=not written_high,
        plus=bool(match["plus"]),
        start=match.start(),
        end=match.end(),
    )


def _plausible(low: float | None, high: float | None) -> bool:
    given = [value for value in (low, high) if value is not None]
    return (
        bool(given)
        and given == sorted(given)
        and all(MIN_PAY <= value <= MAX_PAY for value in given)
    )


def _labelled(before: str, about_other: bool) -> bool:
    """A pay word before the amount, with nothing in between that starts another subject."""
    labels = list(_LABEL.finditer(before))
    if not labels:
        return False
    gap = before[labels[-1].end() :]
    words = re.findall(r"[a-z]+|[^\sa-z]", gap.lower())
    if all(word in _LINKS for word in words):  # "Salary: £60,000 Bonus Pension" is pay
        return True
    if about_other or len(words) > _MAX_GAP_WORDS or _BREAKS.search(gap):
        return False
    return not _JOINS.search(gap) or bool(re.search(r"(?::|\bof|\bis)\s*$", gap, re.I))


def _is_pay(before: str, after: str) -> bool:
    sentence = _SENTENCE_END.split(before)[-1]
    if _NOT_YEARLY.match(after) or _RATE_LABEL.search(sentence):
        return False
    same_item = _NEXT_ITEM.split(sentence)[-1]
    # The first bracket or comma after the amount ends what is said about it.
    about_other = bool(
        _OTHER_SUM.search(same_item) or _OTHER_SUM.search(_NEXT_ITEM.split(after)[0])
    )
    if _labelled(sentence, about_other):
        return True
    return not about_other and bool(_YEARLY.match(after))


def _readings(text: str) -> Iterator[Pay]:
    matches = list(_AMOUNT.finditer(text))
    previous_end = 0
    for number, match in enumerate(matches, start=1):
        next_start = matches[number].start() if number < len(matches) else len(text)
        before = text[max(previous_end, match.start() - _BEFORE) : match.start()]
        after = text[match.end() : min(next_start, match.end() + _AFTER)]
        previous_end = match.end()
        found = _amount(match)
        if found is None or not _plausible(found.low, found.high) or not _is_pay(before, after):
            continue
        only_top = found.single and _ONLY_TOP.search(before)
        only_bottom = found.single and (found.plus or _ONLY_BOTTOM.search(before))
        yield Pay(
            low=None if only_top else found.low,
            high=None if only_bottom and not only_top else found.high,
            currency=found.currency,
            basis="advert_text",
            evidence=f"{before}{match[0]}{after}".strip(),
        )


def text_pay(text: str) -> Pay | None:
    """The yearly pay stated in an advert, in pounds if it is stated in pounds at all."""
    found = list(_readings(_tidy(text or "")))
    return next((pay for pay in found if pay.currency == "GBP"), found[0] if found else None)


def _number(value: Any) -> float | None:
    """A positive number, or None. Sources send 0 or an empty value for "not stated"."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) and number > 0 else None


def _field_basis(raw: dict[str, Any]) -> PayBasis:
    """
    Adzuna is reported to mark pay it predicted with salary_is_predicted "1".

    Its own documentation could not be opened, so any usual form of yes and no is
    accepted, and a reply without the flag is not trusted.
    """
    if "salary_is_predicted" not in raw:
        return "source_field"
    flag = str(raw["salary_is_predicted"]).strip().lower()
    if flag in ("1", "true"):
        return "estimated"
    return "source_field" if flag in ("0", "false") else "unverified"


def source_pay(stated: SourcePay | None) -> Pay | None:
    """Pay from a source's own fields. Amounts that cannot be a year's pay give no reading."""
    if stated is None or not stated.currency:
        return None
    low, high = _number(stated.low), _number(stated.high)
    if not _plausible(low, high):
        return None
    pay = Pay(low, high, stated.currency.upper(), "unverified")
    return replace(pay, basis=_field_basis(stated.raw))


def read_pay(stated: SourcePay | None, text: str) -> Pay | None:
    """The best reading: pay the source states, then the advert text, then an estimate."""
    from_field = source_pay(stated)
    if from_field and from_field.basis == "source_field":
        return from_field
    return text_pay(text) or from_field


def job_pay(job: RawJob) -> Pay | None:
    """The new reading for a job, whatever source it came from."""
    return read_pay(job.source_pay, job.pay_text or job.description)


def stored_basis(
    low: float | None, high: float | None, currency: str | None, reading: Pay | None
) -> PayBasis | None:
    """
    How far the pay stored on a job can be trusted, given a reading of its source.

    The older rule stores one amount as both ends, so "up to £80,000" is stored as
    80,000 to 80,000. It still agrees: every end that the reading states is there.
    """
    if low is None and high is None:
        return None
    if reading is None or reading.currency != (currency or "GBP"):
        return "unverified"
    ends = [(low, reading.low), (high, reading.high)]
    stated = [(old, new) for old, new in ends if new is not None]
    agrees = all(old is not None and abs(old - new) < 1 for old, new in stated)
    return reading.basis if agrees else "unverified"
