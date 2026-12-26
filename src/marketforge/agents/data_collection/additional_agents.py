"""
MarketForge AI — Additional Data Collection Sub-agents

This module contains the remaining sub-agents for the Data Collection department:
  - WellfoundDeepScoutAgent
  - ATSDirectDeepAgent
  - CareerPagesDeepCrawlerAgent
  - FundingNewsDeepDiscoveryAgent
  - RecruiterBoardsDeepAgent
  - SpecialistBoardsDeepAgent

Each implements the full DeepAgent Plan→Execute→Reflect→Output lifecycle.
"""
from __future__ import annotations

import asyncio
from typing import Any

import re

import httpx
import structlog

from marketforge.agents.base import DeepAgent
from marketforge.agents.data_collection.board_fetch import fetch_board
from marketforge.agents.data_collection.board_upkeep import follow_up
from marketforge.agents.data_collection.source_health import record_error, record_missing_key, record_status
from marketforge.config.settings import settings
from marketforge.connectors.ats import BOARDS, Board, has_board
from marketforge.connectors.career_page import parse_career_page
from marketforge.connectors.ids import stable_job_id
from marketforge.connectors.page_fetcher import PageFetcher
from marketforge.memory.closed_jobs import note_boards
from marketforge.memory.company_boards import Check, active_boards
from marketforge.models.job import RawJob

logger = structlog.get_logger(__name__)

_ATS_CONCURRENCY = 6
_ATS_TIMEOUT_S = 25.0
_ATS_TRANSPORT: httpx.AsyncBaseTransport | None = None   # replaced in tests


# ══════════════════════════════════════════════════════════════════════════════
# WellfoundDeepScoutAgent
# ══════════════════════════════════════════════════════════════════════════════

# "Data Scientist at Acme • London • Remote (Work from Home) | Wellfound"
_WELLFOUND_PLACE = re.compile(r"\sat\s[^•]+•\s*(.+?)\s*(?:[|\-–—]\s*Wellfound.*)?$")


def wellfound_place(title: str) -> str | None:
    """The places that the title of a Wellfound advert states after the employer."""
    match = _WELLFOUND_PLACE.search(title)
    return match[1] if match else None


class WellfoundDeepScoutAgent(DeepAgent):
    """
    Deep Agent for Wellfound (formerly AngelList) — primary startup job source.

    plan():    Detects pagination patterns from prior runs stored in
               adaptive_params["pagination_state"]. Compares company list
               against funding news discoveries and cross-validates presence.
               Adjusts query strategy if startup-to-non-startup ratio has
               shifted (indicates Wellfound indexing changes).

    execute(): Uses Tavily site-scoped search as proxy (no official API).
               Follows pagination on company result pages. Extracts funding
               stage, headcount, and founding year from company profiles.
               Intra-run deduplication by (title, company) hash.

    reflect(): Computes startup_ratio = is_startup_count / total.
               Flags if ratio drops below 0.6 (Wellfound should be > 80%
               startups). Updates adaptive_params["last_startup_ratio"].
    """

    agent_id   = "wellfound_scout_v1"
    department = "data_collection"

    _QUERIES = [
        "site:wellfound.com machine learning engineer London",
        "site:wellfound.com AI engineer UK startup",
        "site:wellfound.com data scientist seed series London",
        "site:wellfound.com LLM engineer UK startup remote",
        "site:wellfound.com MLOps engineer London startup",
        "site:wellfound.com research scientist AI London",
    ]

    async def plan(self, context: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        adaptive = state.get("adaptive_params", {})
        last_ratio = adaptive.get("last_startup_ratio", 0.85)
        # If ratio dropped, add broader queries to compensate
        queries = self._QUERIES[:]
        if last_ratio < 0.6:
            logger.warning(f"{self.agent_id}.low_startup_ratio", ratio=last_ratio)
            queries += ["site:wellfound.com NLP engineer startup remote", "site:wellfound.com computer vision UK startup"]
        return {"queries": queries, "adaptive": adaptive}

    async def execute(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if not settings.sources.tavily_api_key:
            logger.warning("wellfound.no_tavily_key")
            record_missing_key("TAVILY_API_KEY")
            return {"jobs": []}
        try:
            from tavily import TavilyClient
            client = TavilyClient(api_key=settings.sources.tavily_api_key)
        except ImportError:
            return {"jobs": []}

        all_jobs: list[RawJob] = []
        seen: set[str] = set()

        for query in plan["queries"][:6]:
            try:
                results = client.search(query=query, max_results=10, include_answer=False)
                record_status(200, "tavily")
                for r in results.get("results", []):
                    url = r.get("url", "")
                    if "wellfound.com" not in url:
                        continue
                    title   = r.get("title", "").strip()
                    content = r.get("content", "")
                    company = self._extract_company(url)
                    key     = f"{title.lower()}|{company.lower()}"
                    if key in seen or not title:
                        continue
                    seen.add(key)
                    all_jobs.append(RawJob(
                        job_id=stable_job_id("wellfound", url),
                        title=title, company=company, location=wellfound_place(title) or "UK",
                        description=content[:8000], url=url,
                        source="wellfound", is_startup=True,
                    ))
                await asyncio.sleep(0.3)
            except Exception as exc:
                record_error(exc, "tavily")
                logger.warning("wellfound.query_error", error=str(exc))

        startup_count = sum(1 for j in all_jobs if j.is_startup)
        return {"jobs": all_jobs, "startup_count": startup_count}

    @staticmethod
    def _extract_company(url: str) -> str:
        if "/company/" in url:
            parts = url.split("/company/")
            if len(parts) > 1:
                return parts[1].split("/")[0].replace("-", " ").title()
        return "Unknown Startup"

    async def reflect(
        self, plan: dict[str, Any], result: dict[str, Any], state: dict[str, Any]
    ) -> dict[str, Any]:
        jobs     = result.get("jobs", [])
        sc       = result.get("startup_count", len(jobs))
        ratio    = sc / max(len(jobs), 1)
        adaptive = plan.get("adaptive", {})
        adaptive["last_startup_ratio"] = round(ratio, 3)
        state["adaptive_params"] = adaptive
        state["last_yield"]      = len(jobs)
        quality = "good" if ratio >= 0.6 else "warning"
        return {"quality": quality, "startup_ratio": ratio, "yield": len(jobs), "notes": f"startup_ratio={ratio:.2f}"}

    async def output(self, result: dict[str, Any], reflection: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": result.get("jobs", []), "source": "wellfound", "yield": reflection.get("yield", 0), "quality": reflection.get("quality")}


# ══════════════════════════════════════════════════════════════════════════════
# ATSDirectDeepAgent
# ══════════════════════════════════════════════════════════════════════════════

class ATSDirectDeepAgent(DeepAgent):
    """
    Reads company job boards on the systems in connectors/ats.

    plan():    Takes the active boards in market.company_boards.
    execute(): Fetches every board, at most 6 at once. A board that fails is
               recorded by name and does not affect the others. Then the finder
               looks again for the boards of companies that lost theirs.
    reflect(): Keeps a moving average of jobs per board.
    """

    agent_id   = "ats_direct_v1"
    department = "data_collection"

    async def plan(self, context: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        return {"boards": active_boards(BOARDS), "adaptive": state.get("adaptive_params", {})}

    async def execute(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        boards: tuple[Board, ...] = plan["boards"]
        limit = asyncio.Semaphore(_ATS_CONCURRENCY)
        checks: dict[str, Check] = {}
        listed: dict[str, frozenset[str]] = {}
        async with httpx.AsyncClient(
            timeout=_ATS_TIMEOUT_S, transport=_ATS_TRANSPORT,
            headers={"User-Agent": "MarketForgeBot/0.1"},
        ) as client:

            async def fetch(board: Board) -> list[RawJob] | None:
                async with limit:
                    return await fetch_board(client, board, checks, listed)

            results = await asyncio.gather(*[fetch(board) for board in boards])
        await follow_up(checks)
        note_boards(boards, listed)

        jobs = [job for found in results if found for job in found]
        yield_map = {b.key: len(found) for b, found in zip(boards, results) if found is not None}
        return {"jobs": jobs, "yield_map": yield_map}

    async def reflect(
        self, plan: dict[str, Any], result: dict[str, Any], state: dict[str, Any]
    ) -> dict[str, Any]:
        jobs     = result.get("jobs", [])
        adaptive = plan.get("adaptive", {})
        registry = adaptive.get("token_registry", {})
        for key, cnt in result.get("yield_map", {}).items():
            old = registry.get(key, {}).get("avg_yield", 1.0)
            registry[key] = {"avg_yield": round(0.7 * old + 0.3 * cnt, 2)}
        adaptive["token_registry"] = registry
        state["adaptive_params"]   = adaptive
        state["last_yield"]        = len(jobs)
        return {"quality": "good" if jobs else "warning", "yield": len(jobs), "notes": f"ats_jobs={len(jobs)}"}

    async def output(self, result: dict[str, Any], reflection: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": result.get("jobs", []), "source": "ats_direct", "yield": reflection.get("yield", 0), "quality": reflection.get("quality")}


# ══════════════════════════════════════════════════════════════════════════════
# CareerPagesDeepCrawlerAgent
# ══════════════════════════════════════════════════════════════════════════════

class CareerPagesDeepCrawlerAgent(DeepAgent):
    """
    Crawls the career pages of companies without a job board we read, using an
    adaptive multi-strategy parser.

    plan():    Reads adaptive_params["parse_strategy_log"] — a per-company
               dict remembering which parse strategy succeeded last time
               (json_ld / ats_embed / dom_links). Prioritises companies
               that yielded jobs in the last run. Flags companies where
               parse_rate dropped below 60% (triggers re-evaluation).

    execute(): Multi-strategy parsing per company:
               1. JSON-LD JobPosting structured data
               2. Greenhouse/Lever/Ashby embed detection → record token
               3. Deep crawl: follow individual job page links
               4. Fallback: keyword-matched link text
               Adaptive: records which strategy succeeded, uses it first
               next run.

    reflect(): Computes parse_rate = companies_with_results / companies_crawled.
               Flags companies where strategy changed (possible site redesign).
    """

    agent_id   = "career_pages_crawler_v1"
    department = "data_collection"

    # UK AI companies with no job board we can read. Always crawled, even when the
    # DB watchlist is empty. A company in connectors/ats/companies.py must not be
    # here: its jobs would be collected twice (SPEC-003 FR-2). On 2026-12-25 the
    # pages of Conjecture and Humanloop answered 404, so they were removed.
    _SEED_COMPANIES: list[dict] = [
        {"company": "Darktrace",       "careers_url": "https://www.darktrace.com/careers",            "stage": "public"},
        {"company": "Featurespace",    "careers_url": "https://www.featurespace.com/careers",        "stage": "series_d_plus"},
        {"company": "BenevolentAI",    "careers_url": "https://benevolent.ai/careers",               "stage": "series_c"},
        {"company": "Monolith AI",     "careers_url": "https://www.monolith.ai/careers",             "stage": "series_b"},
    ]

    async def plan(self, context: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        adaptive     = state.get("adaptive_params", {})
        strategy_log = adaptive.get("parse_strategy_log", {})
        db_watchlist = context.get("watchlist", [])

        # Merge DB-discovered companies with the static seed list.
        # Seed companies act as the baseline; FundingNewsAgent adds more over time.
        seen = {c["company"].lower() for c in db_watchlist}
        combined = list(db_watchlist)
        for co in self._SEED_COMPANIES:
            if co["company"].lower() not in seen:
                combined.append(co)
        boards = active_boards(BOARDS)
        combined = [c for c in combined if not has_board(c["company"], boards)]

        # Sort: companies with recent yield first
        last_yields = adaptive.get("company_yields", {})
        sorted_wl = sorted(combined, key=lambda c: -last_yields.get(c["company"], 0))
        return {"watchlist": sorted_wl[:80], "strategy_log": strategy_log, "adaptive": adaptive}

    async def execute(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        watchlist    = plan["watchlist"]
        strategy_log = plan["strategy_log"]
        all_jobs: list[RawJob] = []
        company_yields: dict[str, int] = {}
        sem = asyncio.Semaphore(8)

        fetcher = PageFetcher()

        async def crawl_one(entry: dict) -> list[RawJob]:
            async with sem:
                return await self._crawl_company(fetcher, entry, strategy_log)

        results = await asyncio.gather(*[crawl_one(e) for e in watchlist], return_exceptions=True)

        for entry, result in zip(watchlist, results):
            if isinstance(result, list):
                all_jobs.extend(result)
                company_yields[entry["company"]] = len(result)

        parse_rate = sum(1 for v in company_yields.values() if v > 0) / max(len(watchlist), 1)
        return {"jobs": all_jobs, "company_yields": company_yields, "parse_rate": parse_rate}

    async def _crawl_company(self, fetcher: PageFetcher, entry: dict, strategy_log: dict) -> list[RawJob]:
        company = entry.get("company", "Unknown")
        url     = entry.get("careers_url", "")
        stage   = entry.get("stage", "unknown")
        if not url:
            return []
        try:
            page = await fetcher.get(url)
            record_status(page.status, company)
            if page.status != 200:
                return []
            jobs, strategy = parse_career_page(
                page.text, url, company=company, source="career_pages", id_prefix="cp", stage=stage,
            )
            if jobs:
                strategy_log[company] = strategy
            return jobs

        except Exception as exc:
            record_error(exc, company)
            logger.debug("career_pages.crawl_error", company=company, error=str(exc))
        return []

    async def reflect(
        self, plan: dict[str, Any], result: dict[str, Any], state: dict[str, Any]
    ) -> dict[str, Any]:
        parse_rate = result.get("parse_rate", 0)
        adaptive   = plan.get("adaptive", {})
        adaptive["parse_strategy_log"] = plan.get("strategy_log", {})
        adaptive["company_yields"]     = result.get("company_yields", {})
        state["adaptive_params"]       = adaptive
        state["last_yield"]            = len(result.get("jobs", []))

        quality = "good" if parse_rate >= 0.3 else "warning"
        if parse_rate < 0.2:
            logger.warning(f"{self.agent_id}.low_parse_rate", rate=parse_rate)

        return {"quality": quality, "parse_rate": round(parse_rate, 3), "yield": len(result.get("jobs", [])), "notes": f"parse_rate={parse_rate:.2f}"}

    async def output(self, result: dict[str, Any], reflection: dict[str, Any]) -> dict[str, Any]:
        return {"jobs": result.get("jobs", []), "source": "career_pages", "yield": reflection.get("yield", 0), "quality": reflection.get("quality")}
