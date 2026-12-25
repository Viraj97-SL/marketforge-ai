"""
Run the board finder over a list of companies and report the result (PLAN-003 T9).

    python -m marketforge.agents.data_collection.find_boards --limit 200
    python -m marketforge.agents.data_collection.find_boards --file companies.csv --save

Without --file, the companies are the employers in market.jobs that have no board
yet. The file has one `company,website` per line; the website is optional. With
--search, Tavily looks up missing websites, one search per company. Nothing is
stored without --save, which also queues the careers pages of companies without a
board for the AI scraper.
"""

from __future__ import annotations

import argparse
import asyncio
from collections import Counter
from collections.abc import Sequence
from pathlib import Path
from typing import NamedTuple

from marketforge.agents.data_collection.board_finder import (
    CompanySite,
    Finding,
    Status,
    find_all,
)
from marketforge.agents.data_collection.board_upkeep import save_findings
from marketforge.agents.data_collection.company_sites import (
    add_websites,
    from_file,
    from_jobs,
    is_agency,
    tavily_search,
)
from marketforge.connectors.ats import BOARDS, has_board
from marketforge.memory.company_boards import active_boards

_LABELS: dict[Status, str] = {
    "found": "boards found",
    "pending": "pending, for you to decide",
    "not_found": "no supported board",
    "blocked": "blocked by the site or its robots.txt",
    "failed": "website or feed could not be read",
}


_ORDER = tuple(_LABELS)


class Selection(NamedTuple):
    sites: list[CompanySite]
    with_board: int
    agencies: int


def select(sites: Sequence[CompanySite], limit: int) -> Selection:
    """Leave out companies that have a board, and recruitment agencies."""
    known = active_boards(BOARDS)
    without = [s for s in sites if not has_board(s.company, known)]
    employers = [s for s in without if not is_agency(s.company)]
    return Selection(employers[:limit], len(sites) - len(without), len(without) - len(employers))


def report(selection: Selection, findings: Sequence[Finding], no_website: int) -> str:
    """One line per company, then the totals."""
    lines = []
    for finding in sorted(findings, key=lambda f: _ORDER.index(f.status)):
        boards = ", ".join(m.board.key for m in finding.matches) or finding.reason or "-"
        lines.append(f"{finding.status:<10} {finding.site.company}: {boards}")
    counts = Counter(f.status for f in findings)
    boards_found = sum(m.accepted for f in findings for m in f.matches)
    lines += [
        "",
        f"Companies already read through a board: {selection.with_board}",
        f"Recruitment agencies left out: {selection.agencies}",
        f"No website known, not checked: {no_website}",
        f"Companies checked: {len(findings)}",
        *[f"  {_LABELS[status]}: {counts[status]}" for status in _ORDER],
        f"Boards accepted: {boards_found}",
        "No board and the careers page needs JavaScript: "
        f"{sum(f.status == 'not_found' and f.needs_browser for f in findings)}",
    ]
    return "\n".join(lines)


async def run(args: argparse.Namespace) -> str:
    sites = from_file(args.file) if args.file else from_jobs()
    selection = select(sites, args.limit)
    search = tavily_search() if args.search else None
    if args.search and search is None:
        raise SystemExit("--search needs TAVILY_API_KEY")
    known = [s for s in await add_websites(selection.sites, search) if s.website]
    findings = await find_all(known)
    if args.save:
        save_findings(findings)
    return report(selection, findings, len(selection.sites) - len(known))


def main(argv: Sequence[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Find the job boards of a list of companies.")
    parser.add_argument("--file", type=Path, help="CSV of company,website; default: stored jobs")
    parser.add_argument("--limit", type=int, default=50, help="most companies to check")
    parser.add_argument("--search", action="store_true", help="look up missing websites (Tavily)")
    parser.add_argument("--save", action="store_true", help="store the boards found")
    print(asyncio.run(run(parser.parse_args(argv))))


if __name__ == "__main__":
    main()
