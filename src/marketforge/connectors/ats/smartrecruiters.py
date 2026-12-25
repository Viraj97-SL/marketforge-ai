"""
SmartRecruiters boards.  GET https://api.smartrecruiters.com/v1/companies/{name}/postings

The list has no description and no public link; both need one more request per
job. A posting is therefore parsed from its list entry with the reply of that
request under "detail". An invented company name answers 200 with zero jobs, so
zero jobs proves nothing (SPEC-003 FR-6).
"""

from __future__ import annotations

import re
from typing import Any

from marketforge.connectors.ats.common import Pay, build, iso_date
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import visible_text

_POSTINGS = "https://api.smartrecruiters.com/v1/companies/{name}/postings"
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,64}")  # it becomes part of a URL
# The company blurb is left out: it is the same on every advert.
_SECTIONS = ("jobDescription", "qualifications", "additionalInformation")


def list_url(board: Board, offset: int = 0) -> str:
    return f"{_POSTINGS.format(name=board.name)}?country=gb&limit=100&offset={offset}"


def detail_url(board: Board, listing: dict[str, Any]) -> str:
    return f"{_POSTINGS.format(name=board.name)}/{listing['id']}"


def page(payload: Any) -> tuple[list[Any], int]:
    """(postings on this page, total number). Raises ValueError for another shape."""
    postings = payload.get("content") if isinstance(payload, dict) else None
    total = payload.get("totalFound") if isinstance(payload, dict) else None
    if not isinstance(postings, list) or not isinstance(total, int):
        raise ValueError("unexpected SmartRecruiters list")
    return postings, total


def _location(listing: dict[str, Any]) -> str | None:
    where = listing.get("location") or {}
    remote = "Remote" if where.get("remote") is True else ""
    return uk_location([Place(where.get("city") or remote, where.get("country"))])


def wanted(listing: dict[str, Any]) -> dict[str, Any] | None:
    """The list entry when it is a UK AI job, so worth a second request."""
    if not _SAFE_ID.fullmatch(listing["id"]):
        raise ValueError("unsafe posting id")
    return listing if _location(listing) and is_ai_ml_title(listing["name"].strip()) else None


def _work_model(listing: dict[str, Any]) -> str:
    where = listing.get("location") or {}
    if where.get("hybrid") is True:
        return "hybrid"
    return "remote" if where.get("remote") is True else "unknown"


def parse(listing: dict[str, Any], board: Board) -> RawJob | None:
    title, detail = listing["name"].strip(), listing["detail"]
    location = _location(listing)
    if location is None or not is_ai_ml_title(title) or detail.get("active") is False:
        return None
    sections = (detail.get("jobAd") or {}).get("sections") or {}
    text = "\n".join((sections.get(name) or {}).get("text") or "" for name in _SECTIONS)
    return build(
        board,
        job_id=f"sr_{listing['id']}",
        title=title,
        location=location,
        description=visible_text(text),
        url=detail["postingUrl"],
        work_model=_work_model(listing),
        posted=iso_date(listing.get("releasedDate")),
        pay=Pay(),
    )
