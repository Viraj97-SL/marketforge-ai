"""robots.txt for the finder and the AI scraper: RFC 9309 rules, failures and caching."""

from __future__ import annotations

import time

import pytest

from marketforge.agents.data_collection.source_health import classify, collect_fetches, record_error
from marketforge.connectors import robots as robots_module
from marketforge.connectors.page_fetcher import Page, PageFetchError, Reason
from marketforge.connectors.robots import Robots, is_allowed, parse_rules, polite_fetcher
from tests.test_connectors.test_page_fetcher import Site, fetcher, redirect, reply, running

ALL = "User-agent: *\nDisallow: /"


class Web:
    """Answers robots.txt requests from a dict and counts them."""

    def __init__(self, answer: str | int | Reason) -> None:
        self.answer = answer
        self.asked: list[str] = []
        self.now = 0.0

    async def fetch(self, url: str) -> Page:
        self.asked.append(url)
        if isinstance(self.answer, int):
            return Page(url, self.answer, "", "text/html")
        if self.answer in ("timeout", "address_refused", "dns_failed"):
            raise PageFetchError(self.answer)  # type: ignore[arg-type]
        return Page(url, 200, self.answer, "text/plain")

    async def outcome(self, url: str = "https://acme.test/careers") -> str:
        try:
            await self.robots(url)
        except PageFetchError as exc:
            return exc.reason
        return "allowed"

    @property
    def robots(self) -> Robots:
        if not hasattr(self, "_robots"):
            self._robots = Robots(self.fetch, clock=lambda: self.now)
        return self._robots


@pytest.mark.parametrize(
    ("text", "path", "allowed"),
    [
        ("", "/jobs", True),
        (ALL, "/jobs", False),
        ("User-agent: *\nDisallow:", "/jobs", True),
        ("User-agent: *\nDisallow: /private", "/jobs", True),
        ("User-agent: *\nDisallow: /jobs", "/jobs/1", False),
        ("User-agent: *\nDisallow: /\nAllow: /jobs", "/jobs", True),
        ("User-agent: *\nAllow: /jobs\nDisallow: /", "/careers", False),
        ("User-agent: *\nDisallow: /jobs\nAllow: /jobs", "/jobs", True),
        ("USER-AGENT : *  # all\r\nDISALLOW : /jobs # no\r\n", "/jobs", False),
        ("\ufeffUser-agent: *\nDisallow: /", "/", False),
        ("Disallow: /", "/", True),  # a rule before any group belongs to nobody
        ("User-agent: *\nDisallow: /*?q=", "/jobs?a=1&q=ml", True),
        ("User-agent: *\nDisallow: /*q=", "/jobs?a=1&q=ml", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/a.pdf", False),
        ("User-agent: *\nDisallow: /*.pdf$", "/a.pdf?x", True),
        ("User-agent: *\nDisallow: /jobs$", "/jobs", False),
        ("User-agent: *\nDisallow: /jobs$", "/jobs/1", True),
        ("User-agent: *\nDisallow: /a*b*b$", "/ab", True),
        ("User-agent: *\nDisallow: /%7Eme/%e2%82%ac", "/~me/€", False),
        ("User-agent: *\nDisallow: /a%2Fb", "/a/b", True),
        ("<!doctype html><title>Acme: home</title>", "/jobs", True),
    ],
)
def test_rules(text: str, path: str, allowed: bool) -> None:
    assert is_allowed(parse_rules(text), path) is allowed


@pytest.mark.parametrize(
    ("text", "allowed"),
    [
        (f"{ALL}\n\nUser-agent: MarketForgeBot\nDisallow: /admin", True),
        (f"User-agent: marketforgebot/2.0\nDisallow: /jobs\n\n{ALL}\nAllow: /jobs", False),
        ("User-agent: OtherBot\nUser-agent: MarketForgeBot\nDisallow: /", False),
        ("User-agent: OtherBot\nDisallow: /", True),
        (f"User-agent: MarketForgeBot\n\n{ALL}", False),  # one group: the lines are consecutive
        ("User-agent: MarketForgeBot\nAllow: /x\n\nUser-agent: marketforgebot\nDisallow: /", False),
    ],
)
def test_our_own_group_comes_before_the_general_one(text: str, allowed: bool) -> None:
    assert is_allowed(parse_rules(text), "/jobs") is allowed


def test_a_hostile_pattern_is_matched_in_linear_time() -> None:
    rules = parse_rules("User-agent: *\nDisallow: /" + "*a" * 5_000 + "b$")
    started = time.perf_counter()
    assert is_allowed(rules, "/" + "a" * 50_000)
    assert time.perf_counter() - started < 2


@pytest.mark.parametrize(
    ("answer", "outcome"),
    [
        (200, "allowed"),  # an empty file
        (401, "allowed"),
        (403, "allowed"),
        (404, "allowed"),
        (429, "allowed"),
        (500, "robots_unavailable"),
        (503, "robots_unavailable"),
        ("timeout", "robots_unavailable"),
        ("dns_failed", "robots_unavailable"),
        ("address_refused", "address_refused"),
        (ALL, "robots_refused"),
    ],
)
async def test_what_each_answer_means(answer: str | int, outcome: str) -> None:
    assert await Web(answer).outcome() == outcome


async def test_answers_are_kept_per_origin_for_a_day_at_most() -> None:
    web = Web(ALL)
    for path in ("/careers", "/jobs"):
        assert await web.outcome(f"https://acme.test{path}") == "robots_refused"
    assert web.asked == ["https://acme.test/robots.txt"]
    await web.outcome("https://jobs.acme.test/")
    web.answer, web.now = "", 24 * 3600 - 1
    assert await web.outcome() == "robots_refused"
    web.now = 24 * 3600
    assert await web.outcome() == "allowed"
    assert web.asked[1:] == ["https://jobs.acme.test/robots.txt", "https://acme.test/robots.txt"]


@pytest.mark.parametrize("reason", ["robots_refused", "robots_unavailable"])
def test_a_refusal_is_reported_as_blocked(reason: Reason) -> None:
    with collect_fetches() as log:
        record_error(PageFetchError(reason, "acme.test"), "Acme")
    assert classify(0, log) == ("blocked", f"Acme {reason}")


async def test_the_fetcher_asks_before_every_hop() -> None:
    async with running(Site()) as site:
        site.pages["/"] = redirect("http://shut.test/jobs")
        site.pages["/jobs"] = reply(b"secret")

        async def robots(url: str) -> Page:
            text = ALL if "shut" in url else ""
            return Page(url, 200, text, "text/plain")

        with pytest.raises(PageFetchError) as caught:
            await fetcher(site, robots=Robots(robots)).get("http://acme.test/")
        assert caught.value.reason == "robots_refused"
        assert [r.split(" ")[1] for r in site.requests] == ["/"]


async def test_the_polite_fetcher_reads_robots_first(monkeypatch: pytest.MonkeyPatch) -> None:
    async with running(Site()) as site:
        site.pages["/robots.txt"] = reply(ALL.encode(), Content_Type="text/plain")
        monkeypatch.setattr(
            robots_module, "PageFetcher", lambda **options: fetcher(site, **options)
        )
        with pytest.raises(PageFetchError) as caught:
            await polite_fetcher().get("http://acme.test/jobs")
        assert caught.value.reason == "robots_refused"
        assert [r.split(" ")[1] for r in site.requests] == ["/robots.txt"]
