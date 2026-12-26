"""
Turn the replies of public job-board APIs into RawJob.

Endpoints are the documented public ones:
  Greenhouse       GET boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true
  Lever            GET api.lever.co/v0/postings/{name}?mode=json
  Ashby            GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true
  Workable         GET apply.workable.com/api/v1/widget/accounts/{name}?details=true
  Recruitee, Teamtailor, Personio and SmartRecruiters: see their own modules.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from marketforge.connectors.ats import personio, recruitee, smartrecruiters, teamtailor
from marketforge.connectors.ats.common import (
    WORK_MODELS,
    YEARLY,
    Pay,
    build,
    each_posting,
    iso_date,
)
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import visible_text

_URLS = {
    "greenhouse": "https://boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true",
    "lever": "https://api.lever.co/v0/postings/{name}?mode=json",
    "ashby": "https://api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true",
    "workable": "https://apply.workable.com/api/v1/widget/accounts/{name}?details=true",
    "recruitee": "https://{name}.recruitee.com/api/offers/",
    "teamtailor": "https://{name}.teamtailor.com/jobs.json",
    "personio": "https://{name}.jobs.personio.de/xml?language=en",
}
# Where each reply keeps its postings. Lever's and Personio's are lists already.
_LIST_KEYS = {
    "greenhouse": "jobs",
    "ashby": "jobs",
    "workable": "jobs",
    "recruitee": "offers",
    "teamtailor": "items",
    "smartrecruiters": "content",
}


def board_url(board: Board) -> str:
    """The feed address, or its first page."""
    if board.platform == "smartrecruiters":
        return smartrecruiters.list_url(board)
    if board.platform == "teamtailor" and "." in board.name:  # a company's own domain
        return f"https://{board.name}/jobs.json"
    return _URLS[board.platform].format(name=board.name)


def decode(board: Board, content: bytes) -> Any:
    """The reply as data. Raises ValueError when it is not in the system's format."""
    return personio.positions(content) if board.platform == "personio" else json.loads(content)


def _parse_greenhouse(job: dict[str, Any], board: Board) -> RawJob | None:
    title = job["title"].strip()
    stated = (job.get("location") or {}).get("name") or ""
    location = uk_location(Place(part) for part in re.split(r"[;|]", stated))
    if location is None or not is_ai_ml_title(title):
        return None
    mode = re.search(r"\b(remote|hybrid)\b", stated, re.I)
    return build(
        board,
        job_id=f"gh_{job['id']}",
        title=title,
        location=location,
        description=visible_text(job.get("content", "")),
        url=job["absolute_url"],
        work_model=mode.group(1).lower() if mode else "unknown",
        posted=iso_date(job.get("first_published")),
        pay=Pay(),
    )


def _lever_pay(job: dict[str, Any]) -> Pay:
    pay = job.get("salaryRange") or {}
    if pay.get("interval") not in YEARLY or not pay.get("currency"):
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
    return build(
        board,
        job_id=f"lv_{job['id']}",
        title=title,
        location=location,
        description=f"{job.get('descriptionPlain') or ''}\n{visible_text(sections)}".strip(),
        url=job["hostedUrl"],
        work_model=WORK_MODELS.get(str(job.get("workplaceType")).lower(), "unknown"),
        posted=datetime.fromtimestamp(created / 1000, tz=UTC).date() if created else None,
        pay=_lever_pay(job),
        raw_pay=job.get("salaryRange"),
    )


def _ashby_pay(job: dict[str, Any]) -> Pay:
    parts = (job.get("compensation") or {}).get("summaryComponents") or []
    yearly = [
        Pay(p.get("minValue"), p.get("maxValue"), p["currencyCode"].upper())
        for p in parts
        if p.get("compensationType") == "Salary"
        and str(p.get("interval")).lower() in YEARLY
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
    mode = WORK_MODELS.get(str(job.get("workplaceType")).lower())
    return build(
        board,
        job_id=f"ash_{job['id']}",
        title=title,
        location=location,
        description=job.get("descriptionPlain") or visible_text(job.get("descriptionHtml") or ""),
        url=job["jobUrl"],
        work_model=mode or ("remote" if job.get("isRemote") else "unknown"),
        posted=iso_date(job.get("publishedAt")),
        pay=_ashby_pay(job),
        raw_pay=(job.get("compensation") or {}).get("summaryComponents"),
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
    return build(
        board,
        job_id=f"wk_{job['shortcode']}",
        title=title,
        location=location,
        description=visible_text(job.get("description") or ""),
        url=job["url"],
        work_model="remote" if job.get("telecommuting") is True else "unknown",
        posted=iso_date(job.get("published_on")),
        pay=Pay(),  # the feed has no pay field
    )


_PARSERS: dict[str, Callable[[dict[str, Any], Board], RawJob | None]] = {
    "greenhouse": _parse_greenhouse,
    "lever": _parse_lever,
    "ashby": _parse_ashby,
    "workable": _parse_workable,
    "recruitee": recruitee.parse,
    "teamtailor": teamtailor.parse,
    "personio": personio.parse,
    "smartrecruiters": smartrecruiters.parse,
}


# Systems whose reply is the full list, with the start of our job IDs and the ID's field.
FULL_LISTS = {"greenhouse": ("gh_", "id"), "lever": ("lv_", "id"), "ashby": ("ash_", "id")}


def listed_ids(board: Board, payload: Any) -> frozenset[str] | None:
    """
    Our IDs of every posting on the board, before any filter for the UK or AI.

    None when the reply cannot prove that a job is gone: the system is not in
    FULL_LISTS, the board is empty, or a posting has no ID.
    """
    if board.platform not in FULL_LISTS:
        return None
    prefix, field = FULL_LISTS[board.platform]
    key = _LIST_KEYS.get(board.platform)
    postings = payload if key is None else payload.get(key)
    if not postings or not all(isinstance(p, dict) and p.get(field) for p in postings):
        return None
    return frozenset(f"{prefix}{posting[field]}" for posting in postings)


def parse_board(board: Board, payload: Any) -> list[RawJob]:
    """
    UK AI/ML jobs from one decoded board reply.

    Raises ValueError when the reply is not the documented shape, or when every
    posting fails to parse.
    """
    key = _LIST_KEYS.get(board.platform)
    postings = payload if key is None else payload.get(key) if isinstance(payload, dict) else None
    if not isinstance(postings, list):
        raise ValueError(f"unexpected response shape from {board.key}")
    parse = _PARSERS[board.platform]
    return each_posting(board, postings, lambda posting: parse(posting, board))
