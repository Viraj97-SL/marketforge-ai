"""
MarketForge AI — Department 1: Adzuna. One title search per role, with paging.
"""
from __future__ import annotations

import asyncio
from typing import Any

import httpx
import structlog

from marketforge.agents.base import DeepAgent
from marketforge.agents.data_collection.source_health import (
    record_error,
    record_missing_key,
    record_status,
)
from marketforge.config.settings import settings
from marketforge.connectors.base import JobSourceConnector
from marketforge.models.job import RawJob
from marketforge.models.pay import SourcePay
from marketforge.utils.visible_text import visible_text

logger = structlog.get_logger(__name__)

ADZUNA_BASE = "https://api.adzuna.com/v1/api/jobs/gb/search"

# ── Job titles to search for ──────────────────────────────────────────────────
_BASE_ROLES = [
    "AI Engineer", "Machine Learning Engineer", "ML Engineer",
    "LLM Engineer", "Data Scientist", "MLOps Engineer",
    "NLP Engineer", "Computer Vision Engineer", "Research Scientist",
    "Applied Scientist", "Data Engineer", "AI Safety Researcher",
    "Generative AI Engineer", "Foundation Model Engineer",
]
_PAGE_SIZE = 50
_MAX_PER_ROLE = 200
# Adzuna does not publish its limits per minute, so requests are spread out.
_PACE_S = 2.5


class AdzunaConnector(JobSourceConnector):
    """Low-level Adzuna API connector — called by AdzunaDeepScoutAgent."""

    source_name = "adzuna"
    daily_quota = settings.sources.adzuna_daily_quota

    def __init__(self, pace_s: float = 0.2) -> None:
        self._app_id  = settings.sources.adzuna_app_id
        self._app_key = settings.sources.adzuna_app_key
        self._calls   = 0
        self._pace_s  = pace_s

    async def search(
        self,
        queries: list[str],
        location: str = "UK",
        max_per_query: int = 50,
    ) -> list[RawJob]:
        jobs: list[RawJob] = []
        async with httpx.AsyncClient(timeout=settings.sources.request_timeout_s) as client:
            for query in queries:
                if self._calls >= self.daily_quota:
                    logger.warning("adzuna.quota_reached", calls=self._calls)
                    break
                try:
                    jobs.extend(await self._all_pages(client, query, max_per_query))
                except httpx.HTTPStatusError as exc:
                    record_error(exc, "adzuna")
                    logger.error("adzuna.http_error", status=exc.response.status_code, query=query[:40])
                except Exception as exc:
                    record_error(exc, "adzuna")
                    # Type only: the message can contain the URL with the API key.
                    logger.error("adzuna.search_error", query=query[:40], error=type(exc).__name__)
        return jobs

    async def _all_pages(
        self, client: httpx.AsyncClient, query: str, wanted: int
    ) -> list[RawJob]:
        """Pages for one job title, until one is not full or enough were read."""
        jobs: list[RawJob] = []
        for page in range(1, -(-wanted // _PAGE_SIZE) + 1):
            if self._calls >= self.daily_quota:
                break
            if self._calls:
                await asyncio.sleep(self._pace_s)
            self._calls += 1
            try:
                found, batch = await self._read_page(client, query, page, min(wanted, _PAGE_SIZE))
            except httpx.HTTPError as exc:
                if not jobs:
                    raise
                record_error(exc, "adzuna")   # keep the pages already read
                break
            jobs.extend(batch)
            if found < _PAGE_SIZE:
                break
        return jobs

    async def _read_page(
        self, client: httpx.AsyncClient, query: str, page: int, size: int
    ) -> tuple[int, list[RawJob]]:
        # The words must be in the title. `what` also reads the advert, so a place
        # added to it ("AI Engineer London") matched nothing.
        params: dict[str, str | int] = {
            "app_id":           self._app_id,
            "app_key":          self._app_key,
            "results_per_page": size,
            "title_only":       query,
            "sort_by":          "date",
            "max_days_old":     8,
        }
        resp = await client.get(f"{ADZUNA_BASE}/{page}", params=params)
        resp.raise_for_status()
        record_status(resp.status_code, "adzuna")
        data = resp.json()

        jobs = []
        for r in data.get("results", []):
            try:
                jobs.append(self._parse(r))
            except Exception as exc:
                logger.debug("adzuna.parse_skip", title=r.get("title", "?"), error=str(exc))
        logger.debug("adzuna.query_done", query=query[:40], page=page, count=len(jobs))
        return len(data.get("results", [])), jobs

    def _parse(self, r: dict) -> RawJob:
        from datetime import datetime
        loc   = r.get("location", {}).get("display_name", "UK")
        desc  = visible_text(r.get("description", ""))
        title = r.get("title", "").strip()
        combined = f"{title} {desc}".lower()

        work_model = "unknown"
        if "remote" in combined:
            work_model = "remote"
        elif "hybrid" in combined:
            work_model = "hybrid"
        elif "on-site" in combined or "onsite" in combined:
            work_model = "onsite"

        posted = None
        if created := r.get("created"):
            try:
                posted = datetime.fromisoformat(created.replace("Z", "+00:00")).date()
            except ValueError:
                pass

        # Adzuna guesses the pay when an advert gives none. A guess is not the
        # employer's figure, so it is left out.
        guessed = str(r.get("salary_is_predicted")).lower() in ("1", "true")
        salary_min = None if guessed else r.get("salary_min")
        salary_max = None if guessed else r.get("salary_max")

        return RawJob(
            job_id=f"adzuna_{r['id']}",
            title=title,
            company=r.get("company", {}).get("display_name", "Unknown"),
            location=loc,
            salary_min=salary_min,
            salary_max=salary_max,
            source_pay=SourcePay(
                r.get("salary_min"),
                r.get("salary_max"),
                "GBP",  # we only call the /gb/ service
                {"salary_is_predicted": r.get("salary_is_predicted")},
            ),
            description=desc[:10_000],
            url=r.get("redirect_url", ""),
            source="adzuna", found_by="feed",
            posted_date=posted,
            work_model=work_model,  # type: ignore[arg-type]
        )


class AdzunaDeepScoutAgent(DeepAgent):
    """
    Deep Agent for the Adzuna API.

    plan():    One title search per role.
    execute(): Runs them one after another, spaced out, up to the daily quota.
    reflect(): Rates the run by its yield.
    output():  Returns the jobs and the source's telemetry.

    It used to drop a search for good after three empty runs. A period without a
    working key therefore dropped all of them, and the source stopped silently.
    """

    agent_id   = "adzuna_deep_scout_v1"
    department = "data_collection"

    async def plan(self, context: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        return {"queries": list(_BASE_ROLES)}

    async def execute(self, plan: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
        if not (settings.sources.adzuna_app_id and settings.sources.adzuna_app_key):
            record_missing_key("ADZUNA_APP_ID or ADZUNA_APP_KEY")
            return {"jobs": []}
        found = await AdzunaConnector(pace_s=_PACE_S).safe_search(
            plan["queries"], max_per_query=_MAX_PER_ROLE
        )
        jobs = list({job.dedup_hash: job for job in found}.values())
        logger.info(f"{self.agent_id}.execute.done", total_jobs=len(jobs), found=len(found))
        return {"jobs": jobs}

    async def reflect(
        self, plan: dict[str, Any], result: dict[str, Any], state: dict[str, Any]
    ) -> dict[str, Any]:
        found = len(result.get("jobs", []))
        state["adaptive_params"] = {"last_yield": found}
        state["last_yield"] = found
        quality = "good" if found >= 20 else ("warning" if found else "poor")
        return {"quality": quality, "yield": found, "notes": f"yield={found}"}

    async def output(self, result: dict[str, Any], reflection: dict[str, Any]) -> dict[str, Any]:
        return {
            "jobs":    result.get("jobs", []),
            "source":  "adzuna",
            "yield":   reflection.get("yield", 0),
            "quality": reflection.get("quality", "unknown"),
        }
