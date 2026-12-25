"""
Read careers pages that have no job feed, with stored recipes (SPEC-003 FR-10 to FR-16).

A model is asked for a recipe at most once a week per page, when there is none or
the stored one no longer fits. See docs/plans/PLAN-004.md.
"""

from __future__ import annotations

import asyncio
from collections import Counter
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog

from marketforge.agents.base import DeepAgent
from marketforge.agents.data_collection.recipe_learner import Lesson, ScraperBudget, learn
from marketforge.agents.data_collection.source_health import (
    is_blocked,
    record_error,
    record_needs_browser,
    record_problem,
    record_status,
)
from marketforge.config.settings import settings
from marketforge.connectors.ats import BOARDS, has_board
from marketforge.connectors.page_fetcher import ROBOTS_REASONS, Page, PageFetchError
from marketforge.connectors.page_kind import built_by_script, job_like, page_kind
from marketforge.connectors.recipes import (
    MIN_JOBS,
    CleanPage,
    Extraction,
    clean,
    extract,
    names_company,
)
from marketforge.connectors.robots import polite_fetcher
from marketforge.memory.company_boards import active_boards
from marketforge.memory.scrape_recipes import RecipeStore, ScrapeSite
from marketforge.models.job import RawJob

logger = structlog.get_logger(__name__)

MAX_SITES = 60  # per run
MAX_CHARS = 2_000_000  # a larger page takes too long to parse
RETRY_AFTER = timedelta(days=7)
_CONCURRENCY = 4
_TITLES_LOGGED = 10

Fetch = Callable[[str], Awaitable[Page]]
SiteOutcome = Literal["ok", "empty", "needs_browser", "blocked", "failed"]


@dataclass(frozen=True)
class Visit:
    outcome: SiteOutcome
    jobs: tuple[RawJob, ...] = ()
    reason: str = ""


def _read(markup: str, url: str) -> CleanPage:
    if len(markup) > MAX_CHARS:
        raise ValueError("page is too large")
    return clean(markup, url)


class SiteScraper:
    def __init__(
        self,
        fetch: Fetch,
        store: RecipeStore,
        budget: ScraperBudget,
        now: datetime | None = None,
    ) -> None:
        self._fetch = fetch
        self._store = store
        self._budget = budget
        self._now = now or datetime.now(UTC)

    async def visit(self, site: ScrapeSite) -> Visit:
        """Read one page and report it once, whatever happens."""
        try:
            visit = await self._visit(site)
        except PageFetchError as exc:
            record_error(exc, site.company)
            refused = exc.reason in ROBOTS_REASONS
            visit = Visit("blocked" if refused else "failed", reason=exc.reason)
        except Exception as exc:  # a page from outside must not stop the others
            record_error(exc, site.company)
            logger.warning("ai_scraper.crashed", company=site.company, error=repr(exc)[:200])
            visit = Visit("failed", reason=type(exc).__name__)
        self._store.record_visit(site.page_url, visit.outcome, visit.reason, self._now)
        return visit

    async def _visit(self, site: ScrapeSite) -> Visit:
        answer = await self._fetch(site.page_url)
        if answer.status != 200:
            record_status(answer.status, site.company)
            outcome: SiteOutcome = "blocked" if is_blocked(answer.status) else "failed"
            return Visit(outcome, reason=f"HTTP {answer.status}")
        page = await asyncio.to_thread(_read, answer.text, answer.url)
        visit = await self._jobs(site, answer.text, page)
        if visit.outcome == "needs_browser":
            record_needs_browser(site.company)
        elif visit.outcome == "failed":
            record_problem(f"{site.company} {visit.reason}")
        else:
            record_status(answer.status, site.company)
        return visit

    async def _jobs(self, site: ScrapeSite, markup: str, page: CleanPage) -> Visit:
        if site.recipe:
            found = extract(site.recipe, page, site.company)
            if found.works:
                return self._found(site, found)
            self._store.quarantine(site, found.quarantined, self._now)
        kind = page_kind(markup, page)
        if kind != "jobs":
            return Visit(kind)
        if problem := self._not_worth_asking(site, page):
            return Visit("failed", reason=problem)
        lesson = await self._learn(site, page)
        if lesson.recipe and lesson.extraction:
            self._store.save_recipe(site.page_url, lesson.recipe, self._now)
            return self._found(site, lesson.extraction)
        if built_by_script(markup, page) and not lesson.quarantined and lesson.called:
            return Visit("needs_browser", reason=lesson.reason)
        return Visit("failed", reason=lesson.reason)

    def _not_worth_asking(self, site: ScrapeSite, page: CleanPage) -> str:
        """Why a model call could not succeed, or is not allowed yet."""
        if job_like(page) < MIN_JOBS:
            return f"fewer than {MIN_JOBS} jobs to learn from"
        if not names_company(page, site.company):
            return "company is not on the page"
        if site.last_attempt_at and self._now - site.last_attempt_at < RETRY_AFTER:
            broken = "recipe stopped working" if site.recipe else "no recipe"
            return f"{broken}, next try after {site.last_attempt_at + RETRY_AFTER:%Y-%m-%d}"
        return ""

    async def _learn(self, site: ScrapeSite, page: CleanPage) -> Lesson:
        self._store.record_attempt(site.page_url, self._now)
        lesson = await learn(site.company, page, self._budget)
        if not lesson.called:  # nothing was asked, so the attempt is given back
            self._store.record_attempt(site.page_url, site.last_attempt_at)
        logger.info(
            "ai_scraper.learned" if lesson.recipe else "ai_scraper.not_learned",
            company=site.company,
            reason=lesson.reason,
        )
        if not lesson.recipe:
            self._store.quarantine(site, lesson.quarantined, self._now)
        return lesson

    def _found(self, site: ScrapeSite, found: Extraction) -> Visit:
        self._store.quarantine(site, found.quarantined, self._now)
        logger.info(
            "ai_scraper.site",
            company=site.company,
            on_page=len(found.verified),
            uk_ai=len(found.jobs),
            quarantined=len(found.quarantined),
            titles=[job.title for job in found.jobs[:_TITLES_LOGGED]],
        )
        return Visit("ok", found.jobs)


class AIScraperAgent(DeepAgent):
    """
    plan():    Takes the pages in market.scrape_recipes of companies without a board.
    execute(): Visits each page once. Report-only mode returns no jobs.
    reflect(): Notes how many pages had each outcome.
    """

    agent_id = "ai_scraper_v1"
    department = "data_collection"
    uses_llm = True

    async def plan(self, context: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        boards = active_boards(BOARDS)
        known = RecipeStore().sites(MAX_SITES)
        return {"sites": [site for site in known if not has_board(site.company, boards)]}

    async def execute(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        sites: Sequence[ScrapeSite] = plan["sites"]
        budget = ScraperBudget()
        scraper = SiteScraper(polite_fetcher().get, RecipeStore(), budget)
        limit = asyncio.Semaphore(_CONCURRENCY)

        async def one(site: ScrapeSite) -> Visit:
            async with limit:
                return await scraper.visit(site)

        visits = await asyncio.gather(*[one(site) for site in sites])
        jobs = [job for visit in visits for job in visit.jobs]
        outcomes = dict(Counter(visit.outcome for visit in visits))
        report_only = settings.sources.ai_scraper_report_only
        logger.info(
            "ai_scraper.done",
            pages=len(sites),
            outcomes=outcomes,
            jobs=len(jobs),
            report_only=report_only,
            cost_usd=round(budget.own.total_usd, 4),
        )
        return {"jobs": [] if report_only else jobs, "found": len(jobs), "outcomes": outcomes}

    async def reflect(
        self, plan: dict[str, Any], result: dict[str, Any], state: dict[str, Any]
    ) -> dict[str, Any]:
        outcomes = result.get("outcomes", {})
        state["last_yield"] = len(result.get("jobs", []))
        good = outcomes.get("ok", 0) + outcomes.get("empty", 0)
        quality = "good" if good * 2 >= sum(outcomes.values()) else "warning"
        return {
            "quality": quality,
            "yield": state["last_yield"],
            "notes": f"found={result.get('found', 0)}, outcomes={outcomes}",
        }

    async def output(self, result: dict[str, Any], reflection: dict[str, Any]) -> dict[str, Any]:
        return {
            "jobs": result.get("jobs", []),
            "source": "ai_scraper",
            "yield": reflection.get("yield", 0),
            "quality": reflection.get("quality"),
        }
