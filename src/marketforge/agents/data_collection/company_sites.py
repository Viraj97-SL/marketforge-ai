"""
Which companies to look up, and where their websites are (SPEC-003, PLAN-003 T9).

The list comes from a CSV file or from our own stored jobs. A stored job gives a
name but rarely a website. Tavily, which other sources already use, can suggest
one, and it counts only when the company's name is the site's domain name.
"""

from __future__ import annotations

import asyncio
import csv
import re
from collections.abc import Callable, Iterable, Iterator
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import structlog
from sqlalchemy import text

from marketforge.agents.data_collection.board_finder import CompanySite
from marketforge.agents.data_collection.source_health import record_error, record_status
from marketforge.config.settings import settings
from marketforge.connectors.ats.companies import company_key
from marketforge.memory import postgres

logger = structlog.get_logger(__name__)

# Reed and Adzuna name the agency that posted an advert, which is not the employer.
_AGENCY = re.compile(
    r"recruit|staffing|\btalent\b|resourcing|personnel|head ?hunt|\bsearch\b|\bagency\b"
    r"|^(?:harnham|empiric|xcede|cord|otta|hays|reed|adecco|randstad|michael page|robert half"
    r"|robert walters|client server|oliver bernard)\b",
    re.I,
)
_NOT_A_COMPANY = frozenset({"", "unknown", "unknownstartup", "confidential", "anonymous"})
_SECOND_LEVEL = frozenset({"co", "org", "ac", "com", "gov", "net"})  # as in acme.co.uk

Search = Callable[[str], list[str]]  # a query gives the addresses of its results


def is_agency(company: str) -> bool:
    return _AGENCY.search(company.strip()) is not None


def _unique(sites: Iterable[CompanySite]) -> Iterator[CompanySite]:
    seen: set[str] = set()
    for site in sites:
        key = company_key(site.company)
        if key not in seen and key not in _NOT_A_COMPANY:
            seen.add(key)
            yield site


def from_file(path: Path) -> list[CompanySite]:
    """Lines of `company,website`, where the website may be left out."""
    with path.open(newline="", encoding="utf-8-sig") as handle:
        rows = [[cell.strip() for cell in row] for row in csv.reader(handle) if row]
    if rows and rows[0][0].lower() == "company":
        rows = rows[1:]
    sites = [CompanySite(row[0], _with_scheme(row[1] if len(row) > 1 else "")) for row in rows]
    return list(_unique(sites))


def _with_scheme(website: str) -> str:
    return website if not website or "://" in website else f"https://{website}"


def from_jobs() -> list[CompanySite]:
    """Employers in market.jobs, those with the most stored jobs first."""
    engine = postgres.get_sync_engine()
    table = "jobs" if engine.dialect.name == "sqlite" else "market.jobs"
    with engine.connect() as conn:
        rows = conn.execute(
            text(f"""
                SELECT company, MAX(
                    CASE WHEN source IN ('career_pages', 'funding_news') THEN url END) AS page
                FROM {table}
                GROUP BY company
                ORDER BY COUNT(*) DESC, company
            """)
        ).all()
    return list(_unique(CompanySite(row.company or "", _origin(row.page or "")) for row in rows))


def _origin(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""


def _own_domain(host: str, company: str) -> str | None:
    """The domain when the company's name is its main part: "Acme AI" is acmeai.com or acme.ai."""
    labels = host.lower().split(".")
    main = -3 if len(labels) > 2 and labels[-2] in _SECOND_LEVEL else -2
    if len(labels) < 2:
        return None
    key = company_key(company)
    name = company_key(labels[main])
    return ".".join(labels[main:]) if key in {name, f"{name}{labels[main + 1]}"} else None


def pick_website(company: str, urls: Iterable[str]) -> str:
    for url in urls:
        domain = _own_domain(urlsplit(url).hostname or "", company)
        if domain:
            return f"https://{domain}"
    return ""


def tavily_search() -> Search | None:
    """The search other sources use, or None without a key."""
    if not settings.sources.tavily_api_key:
        return None
    from tavily import TavilyClient  # type: ignore[import-untyped]

    client = TavilyClient(api_key=settings.sources.tavily_api_key)

    def search(query: str) -> list[str]:
        reply: dict[str, Any] = client.search(query=query, max_results=8)
        return [str(result.get("url", "")) for result in reply.get("results", [])]

    return search


async def add_websites(sites: Iterable[CompanySite], search: Search | None) -> list[CompanySite]:
    """Look up each missing website, within the daily quota. One request at a time."""
    completed = []
    searches = 0
    for site in sites:
        if site.website or search is None or searches >= settings.sources.tavily_daily_quota:
            completed.append(site)
            continue
        searches += 1
        try:
            urls = await asyncio.to_thread(search, f"{site.company} company careers UK")
            record_status(200, "tavily")
        except Exception as exc:  # the client has its own error types
            record_error(exc, "tavily")
            logger.warning("company_sites.search_failed", error=type(exc).__name__)
            urls = []
        website = pick_website(site.company, urls)
        completed.append(replace(site, website=website, certain=False) if website else site)
    return completed
