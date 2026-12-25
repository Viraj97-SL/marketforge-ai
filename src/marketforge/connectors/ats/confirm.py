"""
Read a board's own feed once, to confirm that the board exists and whose it is.

Lever, Ashby and Personio do not name the company in their feed, so there the
board's name in the URL has to do.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from marketforge.connectors.ats import smartrecruiters
from marketforge.connectors.ats.common import each_posting
from marketforge.connectors.ats.companies import Board
from marketforge.connectors.ats.parsers import board_url, decode, parse_board


class Feed(NamedTuple):
    postings: int
    uk_ai: int  # UK jobs with an AI, ML or data title
    company: str | None  # as the feed names it


def confirm_url(board: Board) -> str:
    """The feed address, without Greenhouse's descriptions: those can pass 5 MB."""
    return board_url(board).removesuffix("?content=true")


def _postings(board: Board, payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    key = {"recruitee": "offers", "teamtailor": "items", "smartrecruiters": "content"}
    postings = payload.get(key.get(board.platform, "jobs"))
    return postings if isinstance(postings, list) else []


def _company(board: Board, payload: Any, first: dict[str, Any]) -> Any:
    if board.platform == "workable":
        return payload.get("name")
    if board.platform == "smartrecruiters":
        return (first.get("company") or {}).get("name")
    if board.platform == "teamtailor":
        return ((first.get("_jobposting") or {}).get("hiringOrganization") or {}).get("name")
    return first.get("company_name")  # Greenhouse and Recruitee


def read_feed(board: Board, content: str) -> Feed:
    """Raises ValueError when the reply is not this system's feed."""
    try:
        payload = decode(board, content.encode())
        postings = _postings(board, payload)
        if board.platform == "smartrecruiters":
            smartrecruiters.page(payload)  # checks the shape
            jobs: list[Any] = each_posting(board, postings, smartrecruiters.wanted)
        else:
            jobs = parse_board(board, payload)
        name = _company(board, payload, postings[0] if postings else {})
    except (AttributeError, KeyError, TypeError, RecursionError) as exc:
        raise ValueError(f"unexpected reply from {board.key}") from exc
    return Feed(len(postings), len(jobs), name.strip() if isinstance(name, str) and name else None)
