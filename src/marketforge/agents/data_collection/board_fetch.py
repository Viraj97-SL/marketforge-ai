"""
Fetch one company board and report every request to source_health.

Most systems answer with all jobs at once. SmartRecruiters needs a list, page by
page, then one request per job, which are made one at a time.
"""

from __future__ import annotations

from typing import Any

import httpx
import structlog

from marketforge.agents.data_collection.source_health import (
    is_blocked,
    record_error,
    record_problem,
    record_status,
)
from marketforge.connectors.ats import (
    Board,
    board_url,
    decode,
    listed_ids,
    parse_board,
    smartrecruiters,
)
from marketforge.connectors.ats.common import each_posting
from marketforge.memory.company_boards import Check
from marketforge.models.job import RawJob

logger = structlog.get_logger(__name__)

MAX_PAGES = 10  # of 100 postings; the largest board seen has 92 in the UK
MAX_DETAILS = 60


def _failed(exc: Exception, board: Board) -> None:
    record_error(exc, board.key)
    logger.warning("ats.board_failed", board=board.key, error=type(exc).__name__)


def _problem(board: Board, detail: str) -> None:
    record_problem(f"{board.key} {detail}")
    logger.warning("ats.board_problem", board=board.key, detail=detail)


def _is_gone(exc: Exception) -> bool:
    return isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in {404, 410}


async def fetch_board(
    client: httpx.AsyncClient,
    board: Board,
    checks: dict[str, Check] | None = None,
    listed: dict[str, frozenset[str]] | None = None,
) -> list[RawJob] | None:
    """
    UK AI/ML jobs on one board, or None when it could not be read.

    `checks` notes whether the board still exists. A 503 or a SmartRecruiters
    reply without jobs does not tell, so nothing is noted (SPEC-003 FR-8).
    `listed` gets the ID of every posting on a board that was read in full.
    """
    noted = checks if checks is not None else {}
    try:
        if board.platform == "smartrecruiters":
            found = await _fetch_smartrecruiters(client, board)
            if found:
                noted[board.key] = "ok"
            return found
        resp = await client.get(board_url(board))
        resp.raise_for_status()
        payload = decode(board, resp.content)
        jobs = parse_board(board, payload)
        ids = listed_ids(board, payload)
    except Exception as exc:  # whatever one board does must not stop the others
        _failed(exc, board)
        if _is_gone(exc):
            noted[board.key] = "gone"
        return None
    record_status(resp.status_code, board.key)
    noted[board.key] = "ok"
    if listed is not None and ids is not None:
        listed[board.key] = ids
    return jobs


async def _list_page(client: httpx.AsyncClient, board: Board, offset: int) -> tuple[list[Any], int]:
    resp = await client.get(smartrecruiters.list_url(board, offset))
    resp.raise_for_status()
    page = smartrecruiters.page(resp.json())
    record_status(resp.status_code, board.key)
    return page


async def _listings(client: httpx.AsyncClient, board: Board) -> list[Any]:
    """Every UK posting. A page that fails after the first keeps those before it."""
    found, total = await _list_page(client, board, 0)
    for _ in range(MAX_PAGES - 1):
        if len(found) >= total:
            break
        try:
            postings, total = await _list_page(client, board, len(found))
        except (httpx.HTTPError, ValueError, RecursionError) as exc:
            _failed(exc, board)
            return found
        if not postings:
            break
        found = [*found, *postings]
    if found and len(found) < total:
        _problem(board, f"gave {len(found)} of {total} postings")
    return found


async def _with_details(
    client: httpx.AsyncClient, board: Board, listings: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    complete = []
    for listing in listings:
        try:
            resp = await client.get(smartrecruiters.detail_url(board, listing))
            resp.raise_for_status()
            complete.append({**listing, "detail": resp.json()})
        except (httpx.HTTPError, ValueError, RecursionError) as exc:
            _failed(exc, board)
            if isinstance(exc, httpx.HTTPStatusError) and is_blocked(exc.response.status_code):
                break
            continue
        record_status(resp.status_code, board.key)
    return complete


async def _fetch_smartrecruiters(client: httpx.AsyncClient, board: Board) -> list[RawJob] | None:
    listings = await _listings(client, board)
    if not listings:
        _problem(board, "returned 0 jobs: board not confirmed")
        return []
    matching = each_posting(board, listings, smartrecruiters.wanted)
    # Postings can move between pages while they are read, so one may come twice.
    unique = list({listing["id"]: listing for listing in matching}.values())
    if len(unique) > MAX_DETAILS:
        _problem(board, f"read only {MAX_DETAILS} of {len(unique)} AI jobs")
    postings = await _with_details(client, board, unique[:MAX_DETAILS])
    if unique and not postings:
        return None
    return parse_board(board, {"content": postings})
