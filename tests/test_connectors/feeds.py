"""Invented postings in the shape of each live feed, seen on 2026-12-25."""

from __future__ import annotations

import json
from typing import Any, NamedTuple
from xml.sax.saxutils import escape

from marketforge.connectors.ats import Board, decode, parse_board
from marketforge.models.job import RawJob

RC = Board("recruitee", "acme", "Acme AI")
TT = Board("teamtailor", "acme", "Acme AI")
PS = Board("personio", "acme", "Acme AI")
SR = Board("smartrecruiters", "Acme", "Acme AI")


class Spec(NamedTuple):
    """One posting, described the same way for every system."""

    id: str = "1"
    title: str | None = "Machine Learning Engineer"
    places: tuple[tuple[str, str | None], ...] = (("London", None),)
    remote: bool = False
    html: str = "<p>Build &amp; ship LLMs</p>"
    url: str = "https://jobs.acme.test/1"


def recruitee(s: Spec) -> dict[str, Any]:
    city, country = s.places[0]
    return {
        "id": s.id,
        "title": s.title,
        "status": "published",
        "careers_url": s.url,
        "country_code": country,
        "city": city,
        "location": city,
        "locations": [{"name": c, "city": c, "country": k, "state": None} for c, k in s.places],
        "remote": s.remote,
        "hybrid": False,
        "on_site": not s.remote,
        "published_at": "2026-12-15 10:26:39 UTC",
        "description": s.html,
        "requirements": "<li>PyTorch</li>",
        "salary": {"min": None, "max": None, "period": None, "currency": None},
        "mailbox_email": "job.abc@acme.recruitee.test",
    }


def teamtailor(s: Spec) -> dict[str, Any]:
    return {
        "id": s.id,
        "title": s.title,
        "url": s.url,
        "date_published": "2026-12-15T10:26:39+01:00",
        "content_html": s.html,
        "_jobposting": {
            "@type": "JobPosting",
            "datePosted": "2026-12-15T10:26:39+01:00",
            "jobLocation": [
                {"address": {"addressLocality": c, "addressRegion": None, "addressCountry": k}}
                for c, k in s.places
            ],
        },
    }


def smartrecruiters(s: Spec) -> dict[str, Any]:
    city, country = s.places[0]
    return {
        "id": s.id,
        "name": s.title,
        "releasedDate": "2026-12-15T10:26:39.000Z",
        "location": {"city": city, "country": country, "remote": s.remote, "hybrid": False},
        "company": {"identifier": "Acme", "name": "Acme"},
        "detail": sr_detail(s),
    }


def sr_detail(s: Spec) -> dict[str, Any]:
    return {
        "active": True,
        "postingUrl": s.url,
        "jobAd": {
            "sections": {
                "companyDescription": {"title": "About", "text": "<p>We raised £25 million</p>"},
                "jobDescription": {"title": "Role", "text": s.html},
                "qualifications": {"title": "You", "text": "<li>PyTorch</li>"},
            }
        },
    }


def personio(s: Spec) -> str:
    first, *others = [c for c, _ in s.places]
    name = "" if s.title is None else f"<name>{escape(s.title)}</name>"
    extra = "".join(f"<office>{escape(o)}</office>" for o in others)
    return (
        f"<position><id>{s.id}</id><office>{escape(first)}</office>"
        f"<additionalOffices>{extra}</additionalOffices>{name}"
        "<jobDescriptions><jobDescription><name>Your role</name>"
        f"<value><![CDATA[{s.html}]]></value></jobDescription></jobDescriptions>"
        "<createdAt>2026-12-15T10:26:39+00:00</createdAt>"
        f"<applyUrl>{escape(s.url)}</applyUrl></position>"
    )


def personio_feed(*positions: str) -> bytes:
    body = "".join(positions)
    return f'<?xml version="1.0" encoding="UTF-8"?><workzag-jobs>{body}</workzag-jobs>'.encode()


def body(board: Board, *postings: Any) -> bytes:
    """The reply holding these postings; a Spec is turned into the system's own format."""
    if board.platform == "personio":
        return personio_feed(*(personio(p) if isinstance(p, Spec) else p for p in postings))
    make = {"recruitee": recruitee, "teamtailor": teamtailor, "smartrecruiters": smartrecruiters}
    key = {"recruitee": "offers", "teamtailor": "items", "smartrecruiters": "content"}
    items = [make[board.platform](p) if isinstance(p, Spec) else p for p in postings]
    return json.dumps({key[board.platform]: items}).encode()


def read(board: Board, *postings: Any) -> list[RawJob]:
    return parse_board(board, decode(board, body(board, *postings)))
