"""
Keep market.company_boards up to date during collection (SPEC-003 FR-8, FR-9).

Collection already asks every active board twice a week, so its answers are the
checks: a board that stays gone is marked lost, and the finder looks for a new
one. Startups in funding news go through the finder too. None of this may stop
collection, so failures are logged and collection goes on.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from typing import Any

import structlog

from marketforge.agents.data_collection.board_finder import CompanySite, Finding, find_all
from marketforge.agents.data_collection.company_sites import add_websites, tavily_search
from marketforge.config.settings import settings
from marketforge.connectors.ats import BOARDS, Board, has_board
from marketforge.memory.company_boards import Check, CompanyBoardStore, active_boards
from marketforge.memory.scrape_recipes import RecipeStore

logger = structlog.get_logger(__name__)

LOST_PER_RUN = 5


def save_findings(findings: Sequence[Finding]) -> list[Board]:
    """
    Store every match. Returns the boards that will now be read, and logs each one.

    A company without a board is queued for the AI scraper, which may be switched off.
    """
    store, pages = CompanyBoardStore(), RecipeStore()
    added = []
    for finding in findings:
        if finding.status == "not_found" and finding.careers_page:
            pages.add_site(finding.site.company, finding.careers_page)
        for board, accepted, evidence in finding.matches:
            changed = store.save_match(
                board, accepted=accepted, evidence=evidence, website=finding.site.website
            )
            if not changed:
                continue
            event = "board_finder.added" if accepted else "board_finder.pending"
            logger.info(event, board=board.key, company=board.company, evidence=evidence)
            if accepted:
                added.append(board)
    return added


async def _look_again(store: CompanyBoardStore, now: datetime) -> None:
    lost = store.lost_companies(LOST_PER_RUN)
    if not lost:
        return
    sites = [CompanySite(name, website, is_startup=startup) for name, website, startup in lost]
    findings = await find_all(await add_websites(sites, tavily_search()))
    save_findings(findings)
    store.looked_again([site.company for site in sites], now)
    for finding in findings:
        logger.info(
            "board_finder.looked_again",
            company=finding.site.company,
            status=finding.status,
            reason=finding.reason,
        )


async def follow_up(checks: Mapping[str, Check], now: datetime | None = None) -> None:
    """Record this run's checks, then look again for boards that are lost."""
    if not settings.sources.board_finder_enabled:
        return
    moment = now or datetime.now(UTC)
    try:
        store = CompanyBoardStore()
        for key in store.record_checks(checks, moment):
            logger.warning("company_boards.lost", board=key)
        await _look_again(store, moment)
    except Exception as exc:
        logger.warning("board_upkeep.failed", step="recheck", error=type(exc).__name__)


async def startups_without_board(candidates: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """
    Run the finder over startups from funding news and drop those with a board.

    A pending or missing board changes nothing: the startup's page is still read.
    """
    if not settings.sources.board_finder_enabled:
        return list(candidates)
    try:
        known = active_boards(BOARDS)
        left = [c for c in candidates if not has_board(c["company"], known)]
        findings = await find_all(
            CompanySite(c["company"], c["website"], is_startup=True) for c in left
        )
        save_findings(findings)
    except Exception as exc:
        logger.warning("board_upkeep.failed", step="funding news", error=type(exc).__name__)
        return list(candidates)
    return [c for c, f in zip(left, findings, strict=True) if f.status != "found"]
