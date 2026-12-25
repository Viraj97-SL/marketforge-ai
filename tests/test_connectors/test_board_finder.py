"""SPEC-003 FR-4 to FR-6 (AC-4 to AC-7): from a company's website to a confirmed board."""

from __future__ import annotations

import json
from typing import Any

import pytest

from marketforge.agents.data_collection import board_finder
from marketforge.agents.data_collection.board_finder import (
    BoardFinder,
    CompanySite,
    Finding,
    find_all,
)
from marketforge.agents.data_collection.source_health import classify, collect_fetches
from marketforge.connectors.ats import Board
from marketforge.connectors.ats.confirm import confirm_url, read_feed
from marketforge.connectors.page_fetcher import Page, PageFetchError
from tests.test_connectors.feeds import PS, RC, SR, TT, Spec, body

GH_FEED = "https://boards-api.greenhouse.io/v1/boards/{}/jobs"
LV_FEED = "https://api.lever.co/v0/postings/{}?mode=json"
WK_FEED = "https://apply.workable.com/api/v1/widget/accounts/{}?details=true"
SR_FEED = "https://api.smartrecruiters.com/v1/companies/{}/postings?country=gb&limit=100&offset=0"


def gh_feed(company: str | None, *places: str, title: str = "ML Engineer") -> str:
    jobs = [
        {
            "id": n,
            "title": title,
            "location": {"name": place},
            "absolute_url": f"https://boards.greenhouse.io/x/jobs/{n}",
            "company_name": company,
        }
        for n, place in enumerate(places)
    ]
    return json.dumps({"jobs": jobs})


def lv_feed(*places: str) -> str:
    return json.dumps(
        [
            {
                "id": str(n),
                "text": "ML Engineer",
                "categories": {"location": place},
                "hostedUrl": f"https://jobs.lever.co/x/{n}",
            }
            for n, place in enumerate(places)
        ]
    )


class Web:
    """Pages by address. A string is a 200, a number a status, an error is raised."""

    def __init__(self, pages: dict[str, Any]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    async def get(self, url: str) -> Page:
        self.asked.append(url)
        answer = self.pages.get(url, 404)
        if isinstance(answer, Exception):
            raise answer
        if isinstance(answer, int):
            return Page(url, answer, "", "text/html")
        if isinstance(answer, tuple):  # (address after redirects, text)
            return Page(answer[0], 200, answer[1], "text/html")
        return Page(url, 200, answer, "text/html")


def link(url: str, text: str = "Careers") -> str:
    return f'<a href="{url}">{text}</a>'


async def find(web: Web, company: str = "Acme", **site: Any) -> Finding:
    website = site.pop("website", "https://acme.test/")
    return await BoardFinder(web.get).find(CompanySite(company, website, **site))


def boards(finding: Finding) -> list[tuple[str, bool]]:
    return [(m.board.key, m.accepted) for m in finding.matches]


async def test_luminance_is_found_on_workable_and_confirmed_by_its_feed() -> None:
    feed = {"name": "Luminance", "jobs": []}
    web = Web(
        {
            "https://luminance.test/": link("/careers"),
            "https://luminance.test/careers": link("https://apply.workable.com/luminance-1/"),
            WK_FEED.format("luminance-1"): json.dumps(feed),
        }
    )
    finding = await find(web, "Luminance", website="https://luminance.test/")
    assert finding.status == "found"
    assert boards(finding) == [("workable:luminance-1", True)]
    match = finding.matches[0]
    assert match.board.company == "Luminance"
    assert "linked from https://luminance.test/careers" in match.evidence
    assert "'Luminance'" in match.evidence


async def test_two_boards_of_one_company_are_both_found() -> None:
    web = Web(
        {
            "https://acme.test/": link("/careers")
            + link("https://boards.greenhouse.io/embed/job_board?for=acme"),
            "https://acme.test/careers": link("https://jobs.lever.co/acme-2"),
            GH_FEED.format("acme"): gh_feed("Acme", "London", "Berlin"),
            LV_FEED.format("acme-2"): lv_feed("London"),
        }
    )
    finding = await find(web)
    assert boards(finding) == [("greenhouse:acme", True), ("lever:acme-2", True)]
    assert "2 jobs, 1 UK AI" in finding.matches[0].evidence


async def test_boards_on_an_investors_portfolio_page_are_not_accepted() -> None:
    portfolio = "".join(
        link(f"https://jobs.lever.co/{name}", name) for name in ("wayve", "cleo", "polyai")
    )
    web = Web(
        {
            "https://acme.test/": link("/careers") + portfolio,
            "https://acme.test/careers": "<p>We have no open roles</p>",
            **{LV_FEED.format(n): lv_feed("London") for n in ("wayve", "cleo", "polyai")},
        }
    )
    finding = await find(web, "Acme Ventures")
    assert finding.status == "not_found"
    assert finding.matches == ()
    assert "another company" in finding.reason


async def test_a_large_portfolio_costs_few_requests_and_still_finds_its_own_board() -> None:
    others = [f"startup{n}" for n in range(40)]
    page = "".join(link(f"https://jobs.lever.co/{name}") for name in [*others, "acme"])
    web = Web({"https://acme.test/": page, LV_FEED.format("acme"): lv_feed("London")})
    finding = await find(web)
    assert boards(finding) == [("lever:acme", True)]
    assert sum("lever" in url for url in web.asked) == board_finder.MAX_FEEDS
    assert "41 boards linked, 5 checked" in finding.reason


@pytest.mark.parametrize(
    ("feed_name", "accepted"),
    [("Acme", True), ("ACME Ltd", True), ("Acme Health", False), ("Unrelated", False)],
)
async def test_the_name_in_the_feed_decides(feed_name: str, accepted: bool) -> None:
    """The board name "acme" matches each time, but may belong to a look-alike."""
    web = Web(
        {
            "https://acme.test/": link("https://boards.greenhouse.io/acme"),
            GH_FEED.format("acme"): gh_feed(feed_name, "London"),
        }
    )
    finding = await find(web)
    assert boards(finding) == [("greenhouse:acme", accepted)]
    assert finding.status == ("found" if accepted else "pending")


async def test_a_suggested_website_needs_a_uk_ai_job_as_well() -> None:
    pages = {"https://acme.test/": link("https://boards.greenhouse.io/acme")}
    abroad = gh_feed("Acme", "London, Ontario", "Cambridge, MA")
    web = Web({**pages, GH_FEED.format("acme"): abroad})
    assert (await find(web, certain=False)).status == "pending"
    assert (await find(web)).status == "found"
    web = Web({**pages, GH_FEED.format("acme"): gh_feed("Acme", "London")})
    assert (await find(web, certain=False)).status == "found"
    web = Web({**pages, GH_FEED.format("acme"): gh_feed("Unrelated", "London")})
    assert (await find(web, certain=False)).status == "not_found"


async def test_an_invented_smartrecruiters_name_is_not_confirmed() -> None:
    web = Web(
        {
            "https://acme.test/": link("https://careers.smartrecruiters.com/Acme"),
            SR_FEED.format("Acme"): json.dumps({"totalFound": 0, "content": []}),
        }
    )
    finding = await find(web)
    assert (finding.status, finding.matches) == ("not_found", ())
    assert "invented name" in finding.reason


async def test_a_linked_board_that_is_gone_is_not_found() -> None:
    web = Web({"https://acme.test/": link("https://jobs.lever.co/acme")})
    finding = await find(web)
    assert finding.status == "not_found"
    assert "lever:acme HTTP 404" in finding.reason


@pytest.mark.parametrize(
    ("answer", "status"),
    [
        (503, "failed"),
        (429, "blocked"),
        (PageFetchError("timeout"), "failed"),
        (PageFetchError("robots_refused"), "blocked"),
    ],
)
async def test_a_feed_that_did_not_answer_proves_nothing(answer: Any, status: str) -> None:
    web = Web(
        {
            "https://acme.test/": link("https://jobs.lever.co/acme"),
            LV_FEED.format("acme"): answer,
        }
    )
    assert (await find(web)).status == status


@pytest.mark.parametrize(
    ("answer", "status", "reported"),
    [
        (404, "failed", "failed"),
        (403, "blocked", "blocked"),
        (PageFetchError("robots_refused"), "blocked", "blocked"),
        (PageFetchError("robots_unavailable"), "blocked", "blocked"),
        (PageFetchError("address_refused"), "failed", "failed"),  # a redirect to 10.0.0.1
    ],
)
async def test_an_unreadable_website_is_never_called_not_found(
    answer: Any, status: str, reported: str
) -> None:
    web = Web({"https://acme.test/": answer})
    with collect_fetches() as log:
        finding = await find(web)
    assert finding.status == status
    assert classify(0, log).status == reported
    assert web.asked == ["https://acme.test/"]


async def test_every_request_is_reported() -> None:
    web = Web(
        {
            "https://acme.test/": link("/careers") + link("https://jobs.lever.co/acme"),
            LV_FEED.format("acme"): "<html>not a feed",
        }
    )
    with collect_fetches() as log:
        finding = await find(web)
    assert [f for f in log if f.result != "ok"] == [
        ("failed", "Acme HTTP 404"),
        ("failed", "lever:acme is not a job feed"),
    ]
    assert len(log) == len(web.asked) + 1
    assert "not a job feed" in finding.reason


async def test_usual_addresses_are_tried_without_a_careers_link() -> None:
    web = Web(
        {
            "https://acme.test/": '<div id="root"></div><a href="/careers',
            "https://acme.test/jobs": ("https://jobs.lever.co/acme", "<p>Jobs at Acme</p>"),
            LV_FEED.format("acme"): lv_feed("London"),
        }
    )
    finding = await find(web)
    assert boards(finding) == [("lever:acme", True)]
    assert finding.pages == ("https://acme.test/", "https://jobs.lever.co/acme")


async def test_the_number_of_pages_is_limited() -> None:
    page = "".join(link(f"/careers/{n}") for n in range(50))
    web = Web({f"https://acme.test/careers/{n}": page for n in range(50)})
    web.pages["https://acme.test/"] = page
    await find(web)
    assert len(web.asked) == len(set(web.asked)) == board_finder.MAX_PAGES


async def test_no_website_makes_no_request() -> None:
    web = Web({})
    finding = await find(web, website="")
    assert (finding.status, finding.reason, web.asked) == ("failed", "no website known", [])


async def test_one_company_that_breaks_the_finder_does_not_stop_the_others() -> None:
    web = Web({"https://bad.test/": RuntimeError("boom"), "https://acme.test/": "<p>Hi</p>"})
    sites = [CompanySite("Bad", "https://bad.test/"), CompanySite("Acme", "https://acme.test/")]
    with collect_fetches() as log:
        findings = await find_all(sites, BoardFinder(web.get))
    assert [f.status for f in findings] == ["failed", "not_found"]
    assert ("failed", "Bad RuntimeError") in log


def test_the_default_finder_obeys_robots() -> None:
    fetch: Any = BoardFinder()._fetch
    assert fetch.__self__._robots is not None


@pytest.mark.parametrize(
    ("board", "company"), [(RC, "Acme AI"), (TT, "Acme AI"), (SR, "Acme"), (PS, None)]
)
def test_the_name_in_each_feed(board: Board, company: str | None) -> None:
    place = "gb" if board != PS else None
    reply: Any = body(board, Spec(places=(("London", place),))).decode()
    if board == RC:
        reply = json.loads(reply)
        reply["offers"][0]["company_name"] = "Acme AI"
    if board == TT:
        reply = json.loads(reply)
        reply["items"][0]["_jobposting"]["hiringOrganization"] = {"name": "Acme AI"}
    content = reply if isinstance(reply, str) else json.dumps(reply)
    if board == SR:
        content = json.dumps({**json.loads(content), "totalFound": 1})
    assert read_feed(board, content) == (1, 1, company)


@pytest.mark.parametrize(
    ("board", "content"),
    [
        (Board("greenhouse", "a", "A"), "[]"),
        (Board("greenhouse", "a", "A"), "null"),
        (Board("lever", "a", "A"), '{"ok": false}'),
        (Board("workable", "a", "A"), "[" * 100_000),
        (SR, '{"content": []}'),
        (PS, '<!DOCTYPE x [<!ENTITY a "b">]><workzag-jobs/>'),
    ],
)
def test_other_replies_are_not_feeds(board: Board, content: str) -> None:
    with pytest.raises(ValueError):
        read_feed(board, content)


def test_greenhouse_is_confirmed_without_its_large_descriptions() -> None:
    assert confirm_url(Board("greenhouse", "acme", "A")) == GH_FEED.format("acme")
