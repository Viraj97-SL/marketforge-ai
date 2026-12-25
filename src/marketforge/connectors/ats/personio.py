"""
Personio boards.  GET https://{name}.jobs.personio.de/xml?language=en

The reply is XML from outside, so entities, DTDs and network access are off and
a document that declares a DTD is refused. Without language=en the descriptions
are empty. There is no country: only the name of each office.
"""

from __future__ import annotations

from typing import Any

from lxml import etree  # type: ignore[import-untyped]

from marketforge.connectors.ats.common import Pay, build, iso_date
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import visible_text

_FIELDS = ("id", "name", "office", "createdAt", "applyUrl")


def _position(node: Any) -> dict[str, Any]:
    """One <position> as a dict. Fields that are missing or empty are left out."""
    fields = {field: (node.findtext(field) or "").strip() for field in _FIELDS}
    sections = [
        f"{s.findtext('name') or ''}\n{s.findtext('value') or ''}"
        for s in node.iterfind("jobDescriptions/jobDescription")
    ]
    return {
        **{field: value for field, value in fields.items() if value},
        "additional": [o.text or "" for o in node.iterfind("additionalOffices/office")],
        "description": "\n".join(sections),
    }


def positions(content: bytes) -> list[dict[str, Any]]:
    """Every position in the feed. Raises ValueError for anything but the feed."""
    parser = etree.XMLParser(
        resolve_entities=False, load_dtd=False, dtd_validation=False, no_network=True
    )
    try:
        root = etree.fromstring(content, parser)
    except etree.XMLSyntaxError:
        raise ValueError("Personio reply is not valid XML") from None
    if root.getroottree().docinfo.internalDTD is not None:
        raise ValueError("Personio reply declares a DTD")
    if root.tag != "workzag-jobs":
        raise ValueError("Personio reply is not a job feed")
    return [_position(node) for node in root.iterfind("position")]


def parse(position: dict[str, Any], board: Board) -> RawJob | None:
    title = position["name"]
    offices = [position.get("office", ""), *position["additional"]]
    location = uk_location(Place(office) for office in offices)
    if location is None or not is_ai_ml_title(title):
        return None
    page = f"https://{board.name}.jobs.personio.de/job/{position['id']}"
    return build(
        board,
        job_id=f"ps_{position['id']}",
        title=title,
        location=location,
        description=visible_text(position["description"]),
        url=position.get("applyUrl", page),
        work_model="unknown",
        posted=iso_date(position.get("createdAt")),
        pay=Pay(),
    )
