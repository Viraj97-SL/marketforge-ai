"""
Find a company's job board from its website (SPEC-003 FR-4 to FR-6).

A board is accepted only when a page of the company names it, its own feed
answers, and the company's name matches. A doubtful match is kept as "pending"
for the owner. Every request obeys robots.txt and is reported to source_health.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable, Sequence
from dataclasses import dataclass, field, replace
from typing import Literal, NamedTuple

import structlog

from marketforge.agents.data_collection.source_health import (
    is_blocked,
    record_error,
    record_problem,
    record_status,
)
from marketforge.connectors.ats import Board
from marketforge.connectors.ats.confirm import Feed, confirm_url, read_feed
from marketforge.connectors.board_links import (
    careers_links,
    find_boards,
    is_careers_address,
    listing_links,
    same_site,
    site_domain,
)
from marketforge.connectors.company_names import compare, compare_board_name
from marketforge.connectors.page_fetcher import ROBOTS_REASONS, Page, PageFetchError
from marketforge.connectors.page_kind import job_like, page_kind
from marketforge.connectors.recipes import clean
from marketforge.connectors.robots import polite_fetcher

logger = structlog.get_logger(__name__)

MAX_PAGES = 5  # per company
MAX_FEEDS = 5  # per company; an investor's page can link to dozens
_CONCURRENCY = 8  # companies at once; each host still gets one request at a time
_MAX_CHARS = 2_000_000  # a larger page is not looked at for jobs
_USUAL_PATHS = ("/careers", "/jobs")  # tried when the home page has no careers link

Fetch = Callable[[str], Awaitable[Page]]
Status = Literal["found", "pending", "not_found", "blocked", "failed"]


@dataclass(frozen=True)
class CompanySite:
    company: str
    website: str = ""
    certain: bool = True  # False when a search engine suggested the website
    is_startup: bool = False


class Match(NamedTuple):
    board: Board
    accepted: bool  # False: it waits for the owner
    evidence: str


@dataclass(frozen=True)
class Finding:
    site: CompanySite
    status: Status
    matches: tuple[Match, ...] = ()
    reason: str = ""
    pages: tuple[str, ...] = ()  # the company pages that were read
    # Without a board: the company's own page that seems to list its jobs.
    careers_page: str = ""
    needs_browser: bool = False  # that page is built by JavaScript


@dataclass
class _Visit:
    """What was learned while looking at one company."""

    pages: list[Page] = field(default_factory=list)
    refused: list[str] = field(default_factory=list)
    failed: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)


def judge(site: CompanySite, board: Board, feed: Feed, only_board: bool) -> tuple[bool | None, str]:
    """(accept, why). None means that this is not the company's board."""
    if board.platform == "smartrecruiters" and not feed.postings:
        return None, "0 jobs, which is also the answer for an invented name"
    if feed.company:
        likeness, named = compare(site.company, feed.company), f"feed names {feed.company!r}"
    else:
        likeness = compare_board_name(site.company, board)
        named = "feed names no company, compared with the board name"
    if likeness == "different" and not (only_board and site.certain):
        return None, f"{named}: another company"
    if likeness != "same":
        return False, f"{named}: {likeness} name"
    if not site.certain and not feed.uk_ai:
        return False, f"{named}; website came from a search and the feed has no UK AI job"
    return True, named


def _careers_page(visit: _Visit) -> tuple[str, bool]:
    """
    (address, needs a browser) of the page with the most job titles after the home page.

    Titles also appear on pages about staff, so an address about careers comes first.
    """
    if len(visit.pages) < 2:
        return "", False
    domain = site_domain(visit.pages[0].url)
    own = [p for p in visit.pages[1:] if same_site(p.url, domain) and len(p.text) <= _MAX_CHARS]
    cleaned = [(page, clean(page.text, page.url)) for page in own]
    if not cleaned:
        return "", False
    page, shown = max(cleaned, key=lambda i: (is_careers_address(i[0].url), job_like(i[1])))
    return page.url, page_kind(page.text, shown) == "needs_browser"


class BoardFinder:
    def __init__(self, fetch: Fetch | None = None) -> None:
        self._fetch = fetch or polite_fetcher().get

    async def find(self, site: CompanySite) -> Finding:
        if not site_domain(site.website):
            return Finding(site, "failed", reason="no website known")
        visit = _Visit()
        await self._read_site(site, visit)
        matches = await self._confirm(site, visit)
        careers_page, needs_browser = ("", False) if matches else _careers_page(visit)
        return Finding(
            site,
            self._status(matches, visit),
            matches,
            "; ".join([*visit.refused, *visit.failed, *visit.notes]),
            tuple(page.url for page in visit.pages),
            careers_page,
            needs_browser,
        )

    @staticmethod
    def _status(matches: Sequence[Match], visit: _Visit) -> Status:
        if any(m.accepted for m in matches):
            return "found"
        if matches:
            return "pending"
        # Some pages may answer 404. Without any page, or with a feed that did not
        # answer, "not found" would claim more than we know.
        if visit.refused:
            return "blocked"
        return "failed" if visit.failed else "not_found"

    async def _get(self, url: str, label: str, visit: _Visit) -> Page | None:
        """A page that answered 200, or None after noting why there is none."""
        try:
            page = await self._fetch(url)
        except PageFetchError as exc:
            record_error(exc, label)
            refused = exc.reason in ROBOTS_REASONS
            (visit.refused if refused else visit.failed).append(f"{label} {exc.reason}")
            return None
        record_status(page.status, label)
        if page.status == 200:
            return page
        problem = f"{label} HTTP {page.status}"
        gone = page.status in {404, 410}
        kind = visit.refused if is_blocked(page.status) else visit.notes if gone else visit.failed
        kind.append(problem)
        return None

    async def _read_site(self, site: CompanySite, visit: _Visit) -> None:
        """The home page, then the careers pages it links to, then what those link to."""
        home = await self._get(site.website, site.company, visit)
        if home is None:
            if not visit.refused and not visit.failed:
                visit.failed.append("so no website was read")
            return
        visit.pages.append(home)
        domain = site_domain(home.url)
        queue = careers_links(home.text, home.url)
        queue = queue or [f"https://{domain}{path}" for path in _USUAL_PATHS]
        seen = {site.website, home.url}
        for _ in range(MAX_PAGES - 1):
            url = next((u for u in queue if u not in seen), None)
            if url is None:
                break
            seen.add(url)
            page = await self._get(url, site.company, visit)
            if page is None:
                continue
            seen.add(page.url)
            visit.pages.append(page)
            if same_site(page.url, domain):
                # The list of jobs next: a careers page can link to many other pages.
                listing = listing_links(page.text, page.url)
                queue = [*listing, *queue, *careers_links(page.text, page.url)]

    async def _confirm(self, site: CompanySite, visit: _Visit) -> tuple[Match, ...]:
        linked: dict[str, tuple[Board, str]] = {}
        for page in visit.pages:
            for board in find_boards(page.text, page.url):
                named = replace(board, company=site.company, is_startup=site.is_startup)
                linked.setdefault(board.key.lower(), (named, page.url))
        # A likely name first, because the number of feeds is limited.
        rank = ("same", "similar", "different").index
        closest = sorted(
            linked.values(), key=lambda link: rank(compare_board_name(site.company, link[0]))
        )
        if len(closest) > MAX_FEEDS:
            visit.notes.append(f"{len(closest)} boards linked, {MAX_FEEDS} checked")
        matches = []
        for board, page_url in closest[:MAX_FEEDS]:
            match = await self._check(site, board, page_url, len(linked) == 1, visit)
            if match:
                matches.append(match)
        return tuple(matches)

    async def _check(
        self, site: CompanySite, board: Board, page_url: str, only_board: bool, visit: _Visit
    ) -> Match | None:
        reply = await self._get(confirm_url(board), board.key, visit)
        if reply is None:
            return None
        try:
            feed = read_feed(board, reply.text)
        except ValueError:
            record_problem(f"{board.key} is not a job feed")
            visit.notes.append(f"{board.key} is not a job feed")
            return None
        accept, why = judge(site, board, feed, only_board)
        if accept is None:
            visit.notes.append(f"{board.key}: {why}")
            return None
        evidence = (
            f"linked from {page_url[:200]}; feed answered 200 with {feed.postings} jobs, "
            f"{feed.uk_ai} UK AI; {why}"
        )
        return Match(board, accept, evidence)


async def find_all(
    sites: Iterable[CompanySite], finder: BoardFinder | None = None
) -> list[Finding]:
    """One finding per company. An unexpected error costs only its own company."""
    used = finder or BoardFinder()
    limit = asyncio.Semaphore(_CONCURRENCY)

    async def one(site: CompanySite) -> Finding:
        async with limit:
            try:
                return await used.find(site)
            except Exception as exc:  # pages from outside can break anything
                record_error(exc, site.company)
                logger.warning("board_finder.crashed", company=site.company, error=repr(exc)[:200])
                return Finding(site, "failed", reason=type(exc).__name__)

    return list(await asyncio.gather(*[one(site) for site in sites]))
