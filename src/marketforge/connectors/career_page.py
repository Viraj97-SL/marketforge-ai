"""
Read AI/ML vacancies from a company's own careers page.

Shared by the career-page crawler and the funding-news agent, which each had
their own copy. A vacancy is kept only when the page itself gives a UK
location; both copies used to write "UK" for every job they found.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from marketforge.connectors.ids import stable_job_id
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import is_ai_ml_title
from marketforge.utils.visible_text import element_text, visible_strings, visible_text

_MAX_LINKS = 15
_MAX_CARD_TEXT = 250  # a longer block is a page section, not one vacancy
_MAX_DESCRIPTION = 8_000
# A bare link needs a job noun: "Scaling our LLM stack" is a blog post.
_JOB_NOUN = re.compile(
    r"\b(?:engineer|scientist|researcher|developer|architect|manager|lead|head|director|"
    r"analyst|intern(?:ship)?|specialist|consultant|fellow|technician|programmer)\b",
    re.I,
)


def _postings(node: Any) -> Iterator[dict[str, Any]]:
    """Every JobPosting in a JSON-LD value, including inside lists and @graph."""
    if isinstance(node, list):
        for item in node:
            yield from _postings(item)
    elif isinstance(node, dict):
        kind = node.get("@type")
        if "jobposting" in str(kind).lower():
            yield node
        yield from _postings(node.get("@graph") or [])


def _as_list(value: Any) -> list[Any]:
    return value if isinstance(value, list) else [value] if value else []


def _absolute_url(page_url: str, link: str) -> str | None:
    """The full link, or None when it is malformed or not a web address."""
    try:
        url = urljoin(page_url, link)
    except ValueError:
        return None
    return url if url.lower().startswith(("http://", "https://")) else None


def json_ld_places(posting: dict[str, Any]) -> Iterator[Place]:
    """The places named in a schema.org JobPosting."""
    for location in _as_list(posting.get("jobLocation")):
        address = location.get("address") if isinstance(location, dict) else location
        if isinstance(address, dict):
            country = address.get("addressCountry")
            if isinstance(country, dict):
                country = country.get("name")
            yield Place(
                str(address.get("addressLocality") or address.get("addressRegion") or ""), country
            )
        elif address:
            yield Place(str(address))
    for area in _as_list(posting.get("applicantLocationRequirements")):
        name = area.get("name") if isinstance(area, dict) else area
        yield Place("Remote", str(name or "unknown"))


def _json_ld_jobs(
    soup: BeautifulSoup, page_url: str, base: dict[str, Any], prefix: str
) -> list[RawJob]:
    jobs = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            postings = list(_postings(json.loads(script.string or "null")))
        except (json.JSONDecodeError, RecursionError):  # hostile or broken markup
            continue
        for posting in postings:
            title = str(posting.get("title") or "").strip()
            location = uk_location(json_ld_places(posting))
            if location is None or not is_ai_ml_title(title):
                continue
            url = _absolute_url(page_url, str(posting.get("url") or page_url)) or page_url
            description = visible_text(str(posting.get("description") or ""))
            jobs.append(
                RawJob(
                    job_id=stable_job_id(prefix, f"{url}|{title}"),
                    title=title,
                    location=location,
                    description=description[:_MAX_DESCRIPTION],
                    url=url,
                    **base,
                )
            )
    return jobs


def _one_line(element: Any) -> str:
    return " ".join(element_text(element).split())


def _card_text(link: Any) -> str:
    """Text of the link and of its small surrounding card, where locations sit."""
    parent = link.parent
    text = _one_line(parent) if parent else ""
    single = parent is not None and len(parent.find_all("a", href=True)) == 1
    return text if single and len(text) <= _MAX_CARD_TEXT else _one_line(link)


def _link_jobs(
    soup: BeautifulSoup, page_url: str, base: dict[str, Any], prefix: str
) -> list[RawJob]:
    jobs: dict[str, RawJob] = {}
    for link in soup.find_all("a", href=True):
        title = next((part.strip() for part in visible_strings(link) if part.strip()), "")
        url = _absolute_url(page_url, str(link["href"]))
        if url is None or url in jobs or not 5 <= len(title) <= 100:
            continue
        card = _card_text(link)
        # Drop the title so that "UK Data Scientist" is not taken as an office.
        location = uk_location([Place(card.replace(title, "", 1).strip(" ,-|·"))])
        if location is None or not (_JOB_NOUN.search(title) and is_ai_ml_title(title)):
            continue
        jobs[url] = RawJob(
            job_id=stable_job_id(prefix, url),
            title=title,
            location=location,
            description=card,
            url=url,
            **base,
        )
    return list(jobs.values())[:_MAX_LINKS]


def parse_career_page(
    markup: str,
    page_url: str,
    *,
    company: str,
    source: str,
    id_prefix: str,
    stage: str = "unknown",
) -> tuple[list[RawJob], str]:
    """Return (jobs, strategy), where strategy is "json_ld", "dom_links" or ""."""
    soup = BeautifulSoup(markup, "html.parser")
    base = {
        "company": company,
        "source": source,
        "is_startup": True,
        "company_stage": stage,
        "found_by": "page_data",
    }
    if jobs := _json_ld_jobs(soup, page_url, base, id_prefix):
        return jobs, "json_ld"
    if jobs := _link_jobs(soup, page_url, base, id_prefix):
        return jobs, "dom_links"
    return [], ""
