"""
Tell apart a careers page with jobs, one without, and one that needs a browser.

A page whose jobs are loaded by JavaScript looks empty to us. It must not be
reported as a company without vacancies (SPEC-003 FR-16).
"""

from __future__ import annotations

import re
from typing import Literal

from bs4 import BeautifulSoup, Tag

from marketforge.connectors.recipes import CleanPage

Kind = Literal["jobs", "empty", "needs_browser"]

_JOB_TITLE = re.compile(
    r"\b(?:engineer|scientist|researcher|developer|architect|manager|lead|head of|director|"
    r"analyst|intern|internship|specialist|consultant|fellow|technician|designer|associate|"
    r"assistant|administrator|coordinator|executive|officer|representative|recruiter)\b",
    re.I,
)
_NO_VACANCIES = re.compile(
    r"(?:\bno\b|\bnot\b|n['’]t\b)[^.!?]{0,40}\b(?:vacanc(?:y|ies)|openings?|open (?:roles|"
    r"positions)|positions|roles|jobs)\b|\bnot (?:currently )?hiring\b",
    re.I,
)
_NEEDS_SCRIPT = re.compile(
    r"(?:enable|requires?|need|turn on|activate)\s[^.]{0,30}javascript", re.I
)
# An element that scripts fill in: an app's root, or a list of jobs.
_MOUNT = re.compile(
    r"^(?:root|app|__next|__nuxt|main-app)$|career|vacanc|job|position|opening|greenhouse|lever|"
    r"workday|ashby",
    re.I,
)
_LITTLE_TEXT = 200


def job_like(page: CleanPage) -> int:
    """How many short pieces of text read like a job title."""
    return sum(
        1
        for text in page.soup.stripped_strings
        if 5 <= len(text) <= 100 and not text.endswith((".", "!", "?")) and _JOB_TITLE.search(text)
    )


def _is_empty_mount(tag: Tag) -> bool:
    names = [str(tag.get("id") or ""), *(tag.get("class") or [])]
    return any(_MOUNT.search(n) for n in names) and not tag.get_text(strip=True)


def built_by_script(markup: str, page: CleanPage) -> bool:
    """Whether something suggests that JavaScript adds the content."""
    soup = BeautifulSoup(markup, "html.parser")
    if soup.find("script") is None:
        return False
    if len(page.text) < _LITTLE_TEXT:
        return True
    if any(_NEEDS_SCRIPT.search(tag.get_text(" ")) for tag in soup.find_all("noscript")):
        return True
    return any(_is_empty_mount(tag) for tag in soup.find_all(["div", "section", "ul", "main"]))


def page_kind(markup: str, page: CleanPage) -> Kind:
    if job_like(page):
        return "jobs"
    if _NO_VACANCIES.search(page.text):
        return "empty"
    return "needs_browser" if built_by_script(markup, page) else "empty"
