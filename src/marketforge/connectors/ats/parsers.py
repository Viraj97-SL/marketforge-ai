"""
Turn Greenhouse, Lever, Ashby and Workable responses into RawJob.

Endpoints are the documented public ones:
  Greenhouse  GET boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true
  Lever       GET api.lever.co/v0/postings/{name}?mode=json
  Ashby       GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true
  Workable    GET apply.workable.com/api/v1/widget/accounts/{name}?details=true
"""

from __future__ import annotations

import html
import re
from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, NamedTuple

import structlog

from marketforge.connectors.ats.companies import Board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import (
    classify_role,
    detect_sponsorship,
    extract_salary,
    is_ai_ml_title,
)

logger = structlog.get_logger(__name__)

_MAX_DESCRIPTION = 10_000
_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{name}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{name}?details=true",
}
_WORK_MODELS = {"remote": "remote", "hybrid": "hybrid", "onsite": "onsite", "on-site": "onsite"}
_MIN_SALARY, _MAX_SALARY = 15_000, 500_000
_PAY_WORDS = re.compile(
    r"\b(?:salary|salaries|compensation|base pay|pay range|per annum|per year|p\.a)\b", re.I
)
_NOT_PAY = re.compile(
    r"\b(?:million|billion|budget|allowance|stipend|raised|funding)\b|£\s*[\d.,]+\s*(?:m|bn)\b",
    re.I,
)
_YEARLY = frozenset({"1 year", "per-year-salary", "yearly", "annual"})


class Pay(NamedTuple):
    """Annual pay with the currency it was quoted in."""

    low: float | None = None
    high: float | None = None
    currency: str = "GBP"


def board_url(board: Board) -> str:
    return _URLS[board.platform].format(name=board.name)


def _plain(markup: str) -> str:
    """HTML to text. Greenhouse escapes its HTML once more, hence unescape first."""
    text = re.sub(r"<[^>]+>", " ", html.unescape(markup or ""))
    return re.sub(r"[ \t\xa0]+", " ", html.unescape(text)).strip()


def _iso_date(value: Any) -> date | None:
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00")).date()
    except ValueError:
        return None


def _salary_in_text(description: str) -> Pay:
    """
    A salary stated in the advert text.

    Company adverts are full of other sums ("£500 home office budget", "raised
    £25 million"), so only a sentence about pay counts, within a sane range.
    """
    for sentence in re.split(r"[\n;]|\.\s", description):
        if not _PAY_WORDS.search(sentence) or _NOT_PAY.search(sentence):
            continue
        low, high = extract_salary(sentence)  # reads £ amounts only
        if low and high and _MIN_SALARY <= low <= high <= _MAX_SALARY:
            return Pay(low, high)
    return Pay()


def _build(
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
) -> RawJob:
    if pay.low is None and pay.high is None:
        pay = _salary_in_text(description)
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
        salary_min=pay.low,
        salary_max=pay.high,
        salary_currency=pay.currency,
        work_model=work_model,
        posted_date=posted,
        role_category=role,
        experience_level=level,
        offers_sponsorship=offers,
        citizens_only=citizens,
        is_startup=board.is_startup,
    )


def _parse_greenhouse(job: dict[str, Any], board: Board) -> RawJob | None:
    title = job["title"].strip()
    stated = (job.get("location") or {}).get("name") or ""
    location = uk_location(Place(part) for part in re.split(r"[;|]", stated))
    if location is None or not is_ai_ml_title(title):
        return None
    mode = re.search(r"\b(remote|hybrid)\b", stated, re.I)
    return _build(
        board,
        job_id=f"gh_{job['id']}",
        title=title,
        location=location,
        description=_plain(job.get("content", "")),
        url=job["absolute_url"],
        work_model=mode.group(1).lower() if mode else "unknown",
        posted=_iso_date(job.get("first_published")),
        pay=Pay(),
    )


def _lever_pay(job: dict[str, Any]) -> Pay:
    pay = job.get("salaryRange") or {}
    if pay.get("interval") not in _YEARLY or not pay.get("currency"):
        return Pay()
    return Pay(pay.get("min"), pay.get("max"), pay["currency"].upper())


def _parse_lever(job: dict[str, Any], board: Board) -> RawJob | None:
    title = job["text"].strip()
    where = job.get("categories") or {}
    primary = where.get("location") or ""
    others = [Place(t) for t in where.get("allLocations") or [] if t != primary]
    location = uk_location([Place(primary, job.get("country")), *others])
    if location is None or not is_ai_ml_title(title):
        return None
    created = job.get("createdAt")
    sections = " ".join(
        f"{s.get('text', '')} {s.get('content', '')}" for s in job.get("lists") or []
    )
    return _build(
        board,
        job_id=f"lv_{job['id']}",
        title=title,
        location=location,
        description=f"{job.get('descriptionPlain') or ''}\n{_plain(sections)}".strip(),
        url=job["hostedUrl"],
        work_model=_WORK_MODELS.get(str(job.get("workplaceType")).lower(), "unknown"),
        posted=datetime.fromtimestamp(created / 1000, tz=UTC).date() if created else None,
        pay=_lever_pay(job),
    )


def _ashby_pay(job: dict[str, Any]) -> Pay:
    parts = (job.get("compensation") or {}).get("summaryComponents") or []
    yearly = [
        Pay(p.get("minValue"), p.get("maxValue"), p["currencyCode"].upper())
        for p in parts
        if p.get("compensationType") == "Salary"
        and str(p.get("interval")).lower() in _YEARLY
        and p.get("currencyCode")
    ]
    return next((p for p in yearly if p.currency == "GBP"), yearly[0] if yearly else Pay())


def _ashby_place(item: dict[str, Any]) -> Place:
    address = (item.get("address") or {}).get("postalAddress") or item.get("address") or {}
    return Place(item.get("location") or "", address.get("addressCountry"))


def _parse_ashby(job: dict[str, Any], board: Board) -> RawJob | None:
    title = job["title"].strip()
    if job.get("isListed") is False:
        return None
    location = uk_location(_ashby_place(p) for p in [job, *(job.get("secondaryLocations") or [])])
    if location is None or not is_ai_ml_title(title):
        return None
    # isRemote is also true for hybrid roles, so it is only a fallback.
    mode = _WORK_MODELS.get(str(job.get("workplaceType")).lower())
    return _build(
        board,
        job_id=f"ash_{job['id']}",
        title=title,
        location=location,
        description=job.get("descriptionPlain") or _plain(job.get("descriptionHtml") or ""),
        url=job["jobUrl"],
        work_model=mode or ("remote" if job.get("isRemote") else "unknown"),
        posted=_iso_date(job.get("publishedAt")),
        pay=_ashby_pay(job),
    )


def _workable_places(job: dict[str, Any]) -> list[Place]:
    """
    Offices the advert shows, main one first.

    The city and country are separate fields. An office marked hidden is not
    on the public advert, so it cannot make the job a UK one. "state" is not
    used: the country already decides, and it can read "New South Wales".
    """
    remote = "Remote" if job.get("telecommuting") is True else ""
    shown = [o for o in job.get("locations") or [] if not o.get("hidden")]
    return [
        Place(o.get("city") or remote, o.get("country") or o.get("countryCode"))
        for o in [job, *shown]
    ]


def _parse_workable(job: dict[str, Any], board: Board) -> RawJob | None:
    title = job["title"].strip()
    location = uk_location(_workable_places(job))
    if location is None or not is_ai_ml_title(title):
        return None
    return _build(
        board,
        job_id=f"wk_{job['shortcode']}",
        title=title,
        location=location,
        description=_plain(job.get("description") or ""),
        url=job["url"],
        work_model="remote" if job.get("telecommuting") is True else "unknown",
        posted=_iso_date(job.get("published_on")),
        pay=Pay(),  # the feed has no pay field
    )


_PARSERS: dict[str, Callable[[dict[str, Any], Board], RawJob | None]] = {
    "greenhouse": _parse_greenhouse,
    "lever": _parse_lever,
    "ashby": _parse_ashby,
    "workable": _parse_workable,
}


def parse_board(board: Board, payload: Any) -> list[RawJob]:
    """
    UK AI/ML jobs from one board response.

    Raises ValueError when the response is not the documented shape, or when
    every posting fails to parse, so a changed API is reported as a failure
    and not mistaken for a company with no vacancies.
    """
    postings = (
        payload
        if board.platform == "lever"
        else (payload.get("jobs") if isinstance(payload, dict) else None)
    )
    if not isinstance(postings, list):
        raise ValueError(f"unexpected response shape from {board.key}")
    parsed: list[RawJob] = []
    errors = 0
    for posting in postings:
        try:
            job = _PARSERS[board.platform](posting, board)
        except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError) as exc:
            errors += 1
            logger.warning("ats.posting_skipped", board=board.key, error=type(exc).__name__)
            continue
        if job is not None:
            parsed.append(job)
    if postings and errors == len(postings):
        raise ValueError(f"no posting from {board.key} could be parsed")
    return parsed
