"""
Teamtailor boards.  GET https://{name}.teamtailor.com/jobs.json

The reply is a JSON Feed. Each item carries schema.org JobPosting data, the
same that careers pages use, so places are read by the same code. A company
can use its own domain; its board name is then that domain.
"""

from __future__ import annotations

from typing import Any

from marketforge.connectors.ats.common import Pay, build, iso_date
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.career_page import json_ld_places
from marketforge.connectors.uk_location import uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import visible_text


def parse(item: dict[str, Any], board: Board) -> RawJob | None:
    title = item["title"].strip()
    posting = item.get("_jobposting") or {}
    location = uk_location(json_ld_places(posting))
    if location is None or not is_ai_ml_title(title):
        return None
    return build(
        board,
        job_id=f"tt_{item['id']}",
        title=title,
        location=location,
        description=visible_text(item.get("content_html") or posting.get("description") or ""),
        url=item["url"],
        work_model="remote" if posting.get("jobLocationType") == "TELECOMMUTE" else "unknown",
        posted=iso_date(item.get("date_published") or posting.get("datePosted")),
        pay=Pay(),
    )
