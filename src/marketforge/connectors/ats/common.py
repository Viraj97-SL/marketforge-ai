"""What every job system's parser shares: text, dates, pay and the final RawJob."""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from datetime import date, datetime
from typing import Any, NamedTuple, TypeVar

import structlog

from marketforge.connectors.ats.companies import Board
from marketforge.models.job import RawJob
from marketforge.models.pay import SourcePay
from marketforge.nlp.taxonomy import classify_role, detect_sponsorship, extract_salary

logger = structlog.get_logger(__name__)

T = TypeVar("T")

_MAX_DESCRIPTION = 10_000
WORK_MODELS = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}
MIN_SALARY, MAX_SALARY = 15_000, 500_000
_PAY_WORDS = re.compile(
    r"\b(?:salary|salaries|compensation|base pay|pay range|per annum|per year|p\.a)\b", re.I
)
_NOT_PAY = re.compile(
    r"\b(?:million|billion|budget|allowance|stipend|raised|funding)\b|£\s*[\d.,]+\s*(?:m|bn)\b",
    re.I,
)
YEARLY = frozenset({"1 year", "per-year-salary", "yearly", "annual", "annually", "year"})


class Pay(NamedTuple):
    """Annual pay with the currency it was quoted in."""

    low: float | None = None
    high: float | None = None
    currency: str = "GBP"


def plain(markup: str) -> str:
    """HTML to text. Greenhouse escapes its HTML once more, hence unescape first."""
    text = re.sub(r"<[^>]+>", " ", html.unescape(markup or ""))
    return re.sub(r"[ \t\xa0]+", " ", html.unescape(text)).strip()


def iso_date(value: Any) -> date | None:
    try:
        stamp = str(value).replace("Z", "+00:00").replace(" UTC", "+00:00")
        return datetime.fromisoformat(stamp).date()
    except ValueError:
        return None


def salary_in_text(description: str) -> Pay:
    """
    A salary stated in the advert text.

    Company adverts are full of other sums ("£500 home office budget", "raised
    £25 million"), so only a sentence about pay counts, within a sane range.
    """
    for sentence in re.split(r"[\n;]|\.\s", description):
        if not _PAY_WORDS.search(sentence) or _NOT_PAY.search(sentence):
            continue
        low, high = extract_salary(sentence)  # reads £ amounts only
        if low and high and MIN_SALARY <= low <= high <= MAX_SALARY:
            return Pay(low, high)
    return Pay()


def _source_pay(pay: Pay, raw_pay: Any) -> SourcePay:
    """The feed's own pay object is kept even when its parser could not use it."""
    stated = pay.low is not None or pay.high is not None
    raw = {"feed": raw_pay} if raw_pay else {}
    return SourcePay(pay.low, pay.high, pay.currency if stated else None, raw)


def build(
    board: Board,
    *,
    job_id: str,
    title: str,
    location: str,
    description: str,
    url: str,
    work_model: str,
    posted: date | None,
    pay: Pay,
    raw_pay: Any = None,
) -> RawJob:
    source_pay = _source_pay(pay, raw_pay)
    if pay.low is None and pay.high is None:
        pay = salary_in_text(description)
    role, level = classify_role(title)
    offers, citizens = detect_sponsorship(description)
    return RawJob(
        job_id=job_id,
        title=title,
        company=board.company,
        location=location,
        description=description[:_MAX_DESCRIPTION],
        url=url,
        source="ats_direct",
        found_by="feed",
        salary_min=pay.low,
        salary_max=pay.high,
        salary_currency=pay.currency,
        source_pay=source_pay,
        pay_text=description if len(description) > _MAX_DESCRIPTION else None,
        work_model=work_model,
        posted_date=posted,
        role_category=role,
        experience_level=level,
        offers_sponsorship=offers,
        citizens_only=citizens,
        is_startup=board.is_startup,
    )


def each_posting(board: Board, postings: list[Any], parse: Callable[[Any], T | None]) -> list[T]:
    """
    Parse every posting, skipping those that are malformed or not wanted.

    Raises ValueError when every posting is malformed, so a changed API is
    reported as a failure and not mistaken for a company with no vacancies.
    """
    parsed: list[T] = []
    errors = 0
    for posting in postings:
        try:
            result = parse(posting)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
            errors += 1
            logger.warning("ats.posting_skipped", board=board.key, error=type(exc).__name__)
            continue
        if result is not None:
            parsed.append(result)
    if postings and errors == len(postings):
        raise ValueError(f"no posting from {board.key} could be parsed")
    return parsed
