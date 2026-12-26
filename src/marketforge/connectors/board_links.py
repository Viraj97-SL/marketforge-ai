"""
Find job-board names and careers links in a company's web page (SPEC-003 FR-4).

Pages are read as text, because boards are named in links, iframes and scripts
alike, and the text can still be searched when the HTML is broken.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterator
from typing import NamedTuple
from urllib.parse import parse_qs, urljoin, urlsplit

from bs4 import BeautifulSoup

from marketforge.connectors.ats import Board
from marketforge.connectors.ats.companies import Platform

_URL = re.compile(r"(?:https?:)?//([A-Za-z0-9.-]{4,253})(/[^\s\"'<>\\)`]{0,500})?")
# First path segments that are part of a job system, not a company.
_NOT_A_NAME = frozenset(
    {"embed", "v0", "v1", "v2", "v3", "api", "j", "jobs", "job", "careers", "assets", "static"}
    | {"public", "images", "img", "js", "css", "fonts", "_next", "oneclick-ui", "sr-jobs"}
    | {"login", "users", "posting-api"}
)
_NOT_A_SUBDOMAIN = frozenset(
    {"www", "app", "api", "apply", "help", "support", "docs", "developers", "developer", "blog"}
    | {"status", "get", "go", "info", "jobs", "careers", "career", "cdn", "assets", "static"}
    | {"images", "scripts", "mail", "email", "resources", "learn", "partners", "community"}
)
_FILE = re.compile(r"\.(?:js|css|png|jpe?g|svg|gif|ico|webp|json|xml|txt|html?|woff2?)$", re.I)


class _Rule(NamedTuple):
    platform: Platform
    host: re.Pattern[str]
    path: re.Pattern[str]  # one group: the board's name


def _rule(platform: Platform, host: str, path: str) -> _Rule:
    return _Rule(platform, re.compile(host), re.compile(path))


_FIRST_SEGMENT = r"/([^/?#]+)"
_GREENHOUSE = r"(?:job-)?boards(?:-api)?(?:\.eu)?\.greenhouse\.io"
_PATH_RULES = (  # the first match counts
    _rule("greenhouse", _GREENHOUSE, r"/v1/boards/([^/?#]+)"),
    _rule("greenhouse", _GREENHOUSE, _FIRST_SEGMENT),
    _rule("lever", r"api(?:\.eu)?\.lever\.co", r"/v0/postings/([^/?#]+)"),
    _rule("lever", r"jobs(?:\.eu)?\.lever\.co", _FIRST_SEGMENT),
    _rule("ashby", r"api\.ashbyhq\.com", r"/posting-api/job-board/([^/?#]+)"),
    _rule("ashby", r"jobs\.ashbyhq\.com", _FIRST_SEGMENT),
    _rule(
        "workable", r"(?:apply|www)\.workable\.com", r"/api/(?:v\d/)?(?:widget/)?accounts/([^/?#]+)"
    ),
    _rule("workable", r"apply\.workable\.com", _FIRST_SEGMENT),
    _rule("smartrecruiters", r"api\.smartrecruiters\.com", r"/v1/companies/([^/?#]+)"),
    _rule(
        "smartrecruiters",
        r"(?:jobs|careers)\.smartrecruiters\.com",
        r"/oneclick-ui/company/([^/?#]+)",
    ),
    _rule("smartrecruiters", r"(?:jobs|careers)\.smartrecruiters\.com", _FIRST_SEGMENT),
)
_SUBDOMAINS: tuple[tuple[str, Platform], ...] = (
    (".jobs.personio.de", "personio"),
    (".jobs.personio.com", "personio"),
    (".recruitee.com", "recruitee"),
    (".teamtailor.com", "teamtailor"),
    (".workable.com", "workable"),
)
_CAREERS = re.compile(
    r"\b(?:careers?|jobs?|vacanc(?:y|ies)|join[ _-]?(?:us|our[ _-]team)|work[ _-](?:with|for|at)|"
    r"we(?:'|’|[ _-]a)re[ _-]hiring|hiring|open[ _-](?:roles|positions)|opportunities)\b",
    re.I,
)
# A link to the list of jobs itself, by its text or by the end of its address.
_LISTING_TEXT = re.compile(
    r"\b(?:open (?:roles|positions|opportunities|jobs)|vacancies|(?:current|job) openings"
    r"|(?:all|view|see|search|browse|explore)\b.{0,15}\b(?:jobs|roles|positions|openings))\b",
    re.I,
)
_LISTING_PATH = re.compile(
    r"/(?:jobs|(?:[a-z]+-)?(?:vacancies|openings)|open-(?:roles|positions|opportunities|jobs))/?$",
    re.I,
)
_CAREERS_SEGMENT = re.compile(
    r"(?:[a-z0-9]+-){0,2}(?:careers?|jobs?|vacancies|openings|open-roles|open-positions)"
    r"|(?:careers|jobs)-at-[a-z0-9-]+|join-(?:us|our-team)|work-(?:with|for)-us",
    re.I,
)
# A page in another language: /es/careers, but not /gb/en/careers.
_TRANSLATED = re.compile(r"^/(?!(?:en|gb|uk|us|eu)\b)[a-z]{2}(?:-[a-z]{2})?/", re.I)
# Greenhouse jobs shown on the company's own site: /jobs/{board}/{title}/?gh_jid=123
_GREENHOUSE_ON_SITE = re.compile(
    r"/(?:jobs|careers)/([a-z0-9]+)/[^/?#]+/?\?(?:[^#]*&)?gh_jid=\d+", re.I
)


def _board(platform: Platform, name: str) -> Board | None:
    if name.lower() in _NOT_A_NAME or _FILE.search(name):
        return None
    try:
        return Board(platform, name, "")  # the caller knows the company
    except ValueError:  # such as "${company}" in a script
        return None


def _by_subdomain(host: str) -> Board | None:
    for suffix, platform in _SUBDOMAINS:
        name = host.removesuffix(suffix)
        if name == host or name in _NOT_A_SUBDOMAIN:
            continue
        if "." not in name:
            return _board(platform, name)
        if platform == "teamtailor":  # a region, as in acme.na.teamtailor.com
            return _board(platform, host)
    return None


def _by_path(host: str, target: str) -> Board | None:
    if on_site := _GREENHOUSE_ON_SITE.match(target):
        return _board("greenhouse", on_site[1])  # a guess, which the feed has to confirm
    for rule in _PATH_RULES:
        if not rule.host.fullmatch(host) or not (found := rule.path.match(target)):
            continue
        if rule.platform == "greenhouse" and found[1] == "embed":
            named = parse_qs(urlsplit(target).query).get("for", [""])[0]
            return _board("greenhouse", named)
        return _board(rule.platform, found[1])
    return None


def _on_own_domain(text: str, page_url: str) -> Board | None:
    """A Teamtailor site under the company's own domain, known by its assets."""
    host = (urlsplit(page_url).hostname or "").lower()
    if "teamtailor-cdn.com" not in text or host.endswith(".teamtailor.com"):
        return None
    return _board("teamtailor", host)


def find_boards(markup: str, page_url: str) -> list[Board]:
    """Boards named anywhere in the page or in its address, without a company name."""
    text = html.unescape(re.sub(r"\\u002[fF]|\\/", "/", markup))
    found: dict[str, Board] = {}
    for match in _URL.finditer(f"{page_url} {text}"):
        host = match[1].lower().strip(".")
        board = _by_path(host, match[2] or "") or _by_subdomain(host)
        if board:
            found.setdefault(board.key.lower(), board)
    if own := _on_own_domain(text, page_url):
        found.setdefault(own.key.lower(), own)
    return list(found.values())


def site_domain(url: str) -> str:
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""
    return host.removeprefix("www.")


def same_site(url: str, domain: str) -> bool:
    """Whether a URL is on this domain or one of its subdomains."""
    host = site_domain(url)
    return bool(domain) and (host == domain or host.endswith(f".{domain}"))


def web_url(page_url: str, link: str) -> str | None:
    """The full address without its fragment, or None when it is not a web address."""
    try:
        url = urljoin(page_url, link.strip()).partition("#")[0]
        parts = urlsplit(url)
    except ValueError:
        return None
    return url if parts.scheme in {"http", "https"} and parts.hostname else None


def is_careers_address(url: str) -> bool:
    """Whether the address itself says that a page is about jobs at the company."""
    parts = urlsplit(url)
    if (parts.hostname or "").split(".")[0] in {"careers", "career", "jobs"}:
        return True
    segments = parts.path.rstrip("/").split("/")
    return segments[-1].lower() == "opportunities" or any(
        _CAREERS_SEGMENT.fullmatch(segment) for segment in segments
    )


def _own_links(markup: str, page_url: str) -> Iterator[tuple[str, str]]:
    """(address, text) of the links to other pages of the same site."""
    domain = site_domain(page_url)
    for anchor in BeautifulSoup(markup, "html.parser").find_all("a", href=True):
        url = web_url(page_url, str(anchor["href"]))
        if url is None or not same_site(url, domain) or url == page_url.partition("#")[0]:
            continue
        yield url, anchor.get_text(" ", strip=True)[:80]


def _general_first(url: str) -> tuple[bool, int]:
    path = urlsplit(url).path
    return _TRANSLATED.match(path) is not None, path.rstrip("/").count("/")


def careers_links(markup: str, page_url: str) -> list[str]:
    """Links to the company's own careers pages, most general first and translations last."""
    links = {
        url: None
        for url, label in _own_links(markup, page_url)
        if _CAREERS.search(f"{urlsplit(url).hostname}{urlsplit(url).path}")
        or _CAREERS.search(label)
    }
    return sorted(links, key=_general_first)


def listing_links(markup: str, page_url: str) -> list[str]:
    """Links that seem to lead to the list of open jobs, without translated pages."""
    links = {
        url: None
        for url, label in _own_links(markup, page_url)
        if (_LISTING_TEXT.search(label) or _LISTING_PATH.search(urlsplit(url).path))
        and not _TRANSLATED.match(urlsplit(url).path)
    }
    return sorted(links, key=_general_first)
