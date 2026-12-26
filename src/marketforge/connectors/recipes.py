"""
Extraction recipes: which elements of a careers page hold a job (SPEC-003 FR-10).

A recipe is data that a model wrote, so it is not trusted: it may hold only
simple CSS selectors, and this module decides what each one is used for. Every
value comes from the page. A value that cannot be shown to be there is dropped.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any, NamedTuple
from urllib.parse import urlsplit

import soupsieve
from bs4 import BeautifulSoup, Comment, Tag
from pydantic import BaseModel, ConfigDict, field_validator

from marketforge.connectors.ats.common import MAX_SALARY, MIN_SALARY, iso_date
from marketforge.connectors.board_links import web_url
from marketforge.connectors.ids import stable_job_id
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob, WorkModel
from marketforge.nlp.taxonomy import (
    classify_role,
    detect_sponsorship,
    extract_salary,
    is_ai_ml_title,
)

MIN_JOBS = 3  # a recipe that finds fewer has not shown that it works (FR-12)
MAX_CARDS = 300
_MAX_SELECTOR, _MAX_STEPS = 200, 6
_MAX_DESCRIPTION = 8_000

_NAME = r"-?[A-Za-z_][A-Za-z0-9_-]*"
_STEP = re.compile(
    rf"(?=.)(?:{_NAME}|\*)?(?:[.#]{_NAME}"
    rf"|\[{_NAME}(?:[~^$*|]?=\"[^\"\\\]\s]*\")?\]"
    r"|:(?:first|last)-(?:child|of-type)|:nth-(?:child|of-type)\(\d{1,3}\))*"
)
_COMBINATOR = re.compile(r"\s*>\s*|\s+")
_HIDDEN_STYLE = re.compile(r"display\s*:\s*none|visibility\s*:\s*hidden", re.I)
_PLACE_LABEL = re.compile(
    r"^(?:(?:job|work|office)\s+)?(?:locations?|office)(?:\s*:\s*|\s+[–-]\s+)", re.I
)
_NOT_A_VACANCY = re.compile(
    # Not the word alone: "Speculative Decoding" is a subject, "Talent Network" can be a team.
    r"\bspeculative (?:applica|talent|pipeline|pool|cv|role)|\bspeculative\W*$"
    r"|\btalent (?:pool|community)\b|\bjoin (?:our|the) talent\b|\bgeneral application\b"
    r"|\bexpressions? of interest\b|\bregister (?:your )?interest\b",
    re.I,
)
_NOT_SHOWN = ("script", "style", "template", "noscript", "svg", "iframe", "object")

_DAY_FIRST = re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)?\s+([A-Za-z]{3,9})\.?,?\s+(\d{4})\b")
_MONTH_FIRST = re.compile(r"\b([A-Za-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b")
_NOT_POSTED = re.compile(r"\b(?:clos|deadline|expir|apply by|start|until|ends?\b)", re.I)
_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def _check_selector(selector: str) -> str:
    """Allow tags, classes, ids, attributes and positions. Raises ValueError otherwise."""
    selector = selector.strip()
    steps = _COMBINATOR.split(selector)
    if len(selector) > _MAX_SELECTOR or len(steps) > _MAX_STEPS:
        raise ValueError("selector is too long")
    if not all(_STEP.fullmatch(step) for step in steps):
        raise ValueError("selector uses more than tags, classes, ids, attributes and positions")
    soupsieve.compile(selector)
    return selector


class Recipe(BaseModel):
    """Selectors only. All but `card` are used inside one card; "" means "not given"."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    card: str  # one element per job
    title: str
    location: str
    link: str  # "" when the card itself is the link, or there is none
    posted: str
    pay: str

    @field_validator("card", "title", "location")
    @classmethod
    def required(cls, value: str) -> str:
        return _check_selector(value)

    @field_validator("link", "posted", "pay")
    @classmethod
    def optional(cls, value: str) -> str:
        return _check_selector(value) if value.strip() else ""


class CleanPage(NamedTuple):
    """What a visitor can see."""

    url: str
    soup: BeautifulSoup
    text: str  # normal(), for comparing


class Quarantined(NamedTuple):
    title: str
    location: str
    reason: str


class Extraction(NamedTuple):
    cards: int  # elements the recipe took for a job
    verified: tuple[tuple[str, str], ...]  # (title, location) of each job that is on the page
    jobs: tuple[RawJob, ...]  # those that are UK jobs with an AI, ML or data title
    quarantined: tuple[Quarantined, ...]

    @property
    def works(self) -> bool:
        """Whether the recipe still fits the page: at least half of its cards are jobs."""
        return bool(self.verified) and len(self.verified) * 2 >= self.cards


def normal(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().casefold()


def clean(markup: str, url: str) -> CleanPage:
    """Remove what a visitor cannot see, where instructions to a model like to hide."""
    soup = BeautifulSoup(markup, "html.parser")
    for comment in soup.find_all(string=lambda s: isinstance(s, Comment)):
        comment.extract()
    hidden = [
        tag
        for tag in soup.find_all(True)
        if tag.name in _NOT_SHOWN
        or tag.has_attr("hidden")
        or _HIDDEN_STYLE.search(str(tag.get("style") or ""))
    ]
    for tag in hidden:
        tag.extract()
    return CleanPage(url, soup, normal(soup.get_text(" ")))


def names_company(page: CleanPage, company: str) -> bool:
    """Whether the page itself shows the company's name (FR-14)."""
    words = re.findall(r"\w+", company.casefold())
    name = r"\W*".join(map(re.escape, words))
    return bool(words) and re.search(rf"\b{name}\b", page.text) is not None


def _element(card: Tag, selector: str) -> Tag | None:
    return card.select_one(selector) if selector else None


def _shown(element: Tag | None) -> str:
    return re.sub(r"\s+", " ", element.get_text(" ")).strip() if element else ""


def _link(card: Tag, recipe: Recipe, page_url: str) -> str:
    """The job's address, or the page's when the card has no usable link."""
    element = _element(card, recipe.link) or card
    url = web_url(page_url, str(element.get("href") or ""))
    return page_url if url is None or urlsplit(url).username is not None else url


def _written_date(text: str) -> date | None:
    """ "3 December 2026" or "Dec 3, 2026". Never 03/12/2026, which has two meanings."""
    if found := _DAY_FIRST.search(text):
        day, month, year = found.groups()
    elif found := _MONTH_FIRST.search(text):
        month, day, year = found.groups()
    else:
        return None
    if month[:3].lower() not in _MONTHS:
        return None
    try:
        return date(int(year), _MONTHS.index(month[:3].lower()) + 1, int(day))
    except ValueError:
        return None


def _posted(element: Tag | None, today: date) -> date | None:
    text = _shown(element)
    if element is None or _NOT_POSTED.search(text):
        return None
    found = iso_date(element.get("datetime") or text) or _written_date(text)
    return found if found and found <= today else None


def _pay(text: str) -> tuple[float | None, float | None]:
    """A yearly salary in pounds, only when both ends are plausible."""
    low, high = extract_salary(text) if "£" in text else (None, None)
    if low and high and MIN_SALARY <= low <= high <= MAX_SALARY:
        return low, high
    return None, None


def _work_model(location: str) -> WorkModel:
    lowered = location.casefold()
    return "hybrid" if "hybrid" in lowered else "remote" if "remote" in lowered else "unknown"


def _job(card: Tag, recipe: Recipe, page: CleanPage, company: str, found: Any) -> RawJob | None:
    title = found[0]
    stated = _PLACE_LABEL.sub("", found[1])
    location = uk_location([Place(stated)])
    if location is None or not is_ai_ml_title(title) or _NOT_A_VACANCY.search(title):
        return None
    text = _shown(card)
    url = _link(card, recipe, page.url)
    low, high = _pay(_shown(_element(card, recipe.pay)))
    role, level = classify_role(title)
    offers, citizens = detect_sponsorship(text)
    return RawJob.model_validate(
        {
            "job_id": stable_job_id("ai", f"{url}|{title}|{location}"),
            "title": title,
            "company": company,
            "location": location,
            "description": text[:_MAX_DESCRIPTION],
            "url": url,
            "source": "ai_scraper",
            "found_by": "ai_recipe",
            "salary_min": low,
            "salary_max": high,
            "work_model": _work_model(stated),
            "posted_date": _posted(_element(card, recipe.posted), datetime.now(UTC).date()),
            "role_category": role,
            "experience_level": level,
            "offers_sponsorship": offers,
            "citizens_only": citizens,
        }
    )


def on_page(page: CleanPage, title: str, location: str) -> str:
    """Why this job cannot be shown to be on the page, or ""."""
    if not 3 <= len(title) <= 150:
        return "no usable title"
    if not 2 <= len(location) <= 150:
        return "no usable location"
    if normal(title) not in page.text:
        return "title is not on the page"
    return "" if normal(location) in page.text else "location is not on the page"


def extract(recipe: Recipe, page: CleanPage, company: str) -> Extraction:
    """Run a recipe. Calls no model."""
    cards = page.soup.select(recipe.card, limit=MAX_CARDS)
    named = names_company(page, company)
    verified: list[tuple[str, str]] = []
    jobs: dict[str, RawJob] = {}
    quarantined: list[Quarantined] = []
    for card in cards:
        title = _shown(_element(card, recipe.title))
        location = _shown(_element(card, recipe.location))
        reason = on_page(page, title, location) if named else "company is not on the page"
        if reason:
            quarantined.append(Quarantined(title[:200], location[:200], reason))
            continue
        verified.append((title, location))
        if job := _job(card, recipe, page, company, (title, location)):
            jobs[job.job_id] = job
    return Extraction(len(cards), tuple(verified), tuple(jobs.values()), tuple(quarantined))


def missing_jobs(
    extraction: Extraction, claimed: Sequence[tuple[str, str]]
) -> list[tuple[str, str]]:
    """The claimed (title, location) pairs that the recipe does not find."""
    found = {(normal(title), normal(location)) for title, location in extraction.verified}
    return [c for c in claimed if (normal(c[0]), normal(c[1])) not in found]
