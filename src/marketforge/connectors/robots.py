"""
robots.txt, read under our own user agent, following RFC 9309.

Only the board finder and the AI scraper use this (SPEC-003). A 4xx answer means
there are no rules. A server error or a network error means that we do not know
the rules, so nothing on that host is read. Answers are kept for 24 hours.
"""

from __future__ import annotations

import re
import time
from collections.abc import Awaitable, Callable, Iterator, Sequence
from typing import NamedTuple
from urllib.parse import quote, urlsplit

from marketforge.connectors.page_fetcher import USER_AGENT, Page, PageFetcher, PageFetchError

CACHE_S = 24 * 3600.0
_MAX_CHARS = 500 * 1024  # the least that RFC 9309 asks a crawler to read
_TOKEN = USER_AGENT.partition("/")[0].lower()
_PRODUCT = re.compile(r"[a-z_-]+|\*")
_ESCAPED = re.compile(r"%([0-9A-Fa-f]{2})")
_UNRESERVED = re.compile(r"[A-Za-z0-9._~-]")


class Rule(NamedTuple):
    allow: bool
    path: str


def _normal(path: str) -> str:
    """One spelling for each path, so that "/%7Eme" and "/~me" compare as equal."""

    def decode(match: re.Match[str]) -> str:
        char = chr(int(match[1], 16))
        return char if _UNRESERVED.fullmatch(char) else match[0].upper()

    return quote(_ESCAPED.sub(decode, path), safe="%/?#[]@!$&'()*+,;=:~\"<>\\^`{|} ")


def _records(text: str) -> Iterator[tuple[str, str]]:
    for line in text[:_MAX_CHARS].lstrip("\ufeff").splitlines():
        key, colon, value = line.partition("#")[0].partition(":")
        if colon:
            yield key.strip().lower(), value.strip()


def parse_rules(text: str, token: str = _TOKEN) -> tuple[Rule, ...]:
    """The rules for this crawler: its own groups, or else those for "*"."""
    groups: dict[str, list[Rule]] = {}
    agents: list[str] = []
    naming = False  # consecutive user-agent lines share one group
    for key, value in _records(text):
        if key == "user-agent":
            product = _PRODUCT.match(value.lower())
            agents = [*(agents if naming else []), product[0] if product else ""]
            groups.setdefault(agents[-1], [])
            naming = True
        elif key in {"allow", "disallow"}:
            naming = False
            for agent in agents if value else []:
                groups[agent].append(Rule(key == "allow", _normal(value)))
    return tuple(groups.get(token, groups.get("*", [])))


def _matches(pattern: str, path: str) -> bool:
    """Match "*" and a final "$" in linear time: the pattern comes from outside."""
    anchored = pattern.endswith("$")
    first, *rest = pattern.removesuffix("$").split("*")
    if not path.startswith(first):
        return False
    if anchored and not rest:
        return path == first
    last = rest.pop() if anchored else ""
    position = len(first)
    for part in rest:
        found = path.find(part, position)
        if found < 0:
            return False
        position = found + len(part)
    return not anchored or (path.endswith(last) and len(path) - len(last) >= position)


def is_allowed(rules: Sequence[Rule], path: str) -> bool:
    """The longest matching rule decides, and "allow" wins a tie."""
    path = _normal(path)
    matching = [(len(rule.path), rule.allow) for rule in rules if _matches(rule.path, path)]
    return max(matching, default=(0, True))[1]


class _Known(NamedTuple):
    rules: tuple[Rule, ...] | None  # None: they could not be read
    until: float


class Robots:
    """`await robots(url)` returns when the URL may be read, and raises when not."""

    def __init__(
        self,
        fetch: Callable[[str], Awaitable[Page]],
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._fetch = fetch
        self._clock = clock
        self._known: dict[str, _Known] = {}

    async def __call__(self, url: str) -> None:
        parts = urlsplit(url)
        origin = f"{parts.scheme}://{parts.netloc}"
        known = self._known.get(origin)
        if known is None or known.until <= self._clock():
            known = _Known(await self._read(origin), self._clock() + CACHE_S)
            self._known[origin] = known
        host = parts.hostname or ""
        if known.rules is None:
            raise PageFetchError("robots_unavailable", host)
        path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
        if not is_allowed(known.rules, path):
            raise PageFetchError("robots_refused", host)

    async def _read(self, origin: str) -> tuple[Rule, ...] | None:
        try:
            page = await self._fetch(f"{origin}/robots.txt")
        except PageFetchError as exc:
            if exc.reason == "address_refused":  # not a public host: say so
                raise
            return None
        if page.status == 200:
            return parse_rules(page.text)
        return () if 400 <= page.status < 500 else None


def polite_fetcher() -> PageFetcher:
    """A page fetcher that also obeys robots.txt, on every redirect as well."""
    return PageFetcher(robots=Robots(PageFetcher().get))
