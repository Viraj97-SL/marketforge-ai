"""SPEC-003 FR-8 and FR-9, and the command of PLAN-003 T9."""

from __future__ import annotations

from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import text

from marketforge.agents.data_collection import (
    additional_agents,
    board_finder,
    board_upkeep,
    company_sites,
    find_boards,
    funding_news_agent,
)
from marketforge.agents.data_collection.board_finder import CompanySite
from marketforge.agents.data_collection.source_health import collect_fetches
from marketforge.config.settings import settings
from marketforge.connectors.ats import Board
from marketforge.memory import postgres
from marketforge.memory.company_boards import CompanyBoardStore
from marketforge.models.job import RawJob
from tests.test_connectors.test_board_finder import LV_FEED, Web, link, lv_feed

DAY = timedelta(days=1)
START = datetime(2027, 1, 5, 7, tzinfo=UTC)
OLD = Board("greenhouse", "old", "Acme")


@pytest.fixture(autouse=True)
def tables(empty_database: None, monkeypatch: pytest.MonkeyPatch) -> None:
    postgres.init_database()
    monkeypatch.setattr(additional_agents, "BOARDS", (OLD,))
    for module in (board_upkeep, find_boards):
        monkeypatch.setattr(module, "BOARDS", ())


def rows() -> dict[str, str]:
    return {f"{r['platform']}:{r['name']}": r["status"] for r in CompanyBoardStore().rows()}


def use(monkeypatch: pytest.MonkeyPatch, pages: dict[str, Any]) -> Web:
    """Let every finder read these pages instead of the network."""
    web = Web(pages)
    monkeypatch.setattr(board_finder, "polite_fetcher", lambda: web)
    return web


ACME_SITE = {"https://acme.test": link("https://jobs.lever.co/acme"), LV_FEED.format("acme"): ""}
ACME_SITE[LV_FEED.format("acme")] = lv_feed("London")


async def collect(monkeypatch: pytest.MonkeyPatch, status: int) -> dict[str, Any]:
    transport = httpx.MockTransport(lambda _: httpx.Response(status, json={"jobs": []}))
    monkeypatch.setattr(additional_agents, "_ATS_TRANSPORT", transport)
    agent = additional_agents.ATSDirectDeepAgent()
    return await agent.execute(await agent.plan({}, {}), {})


def at(monkeypatch: pytest.MonkeyPatch, moment: datetime) -> None:
    clock = SimpleNamespace(now=lambda tz: moment)
    monkeypatch.setattr(board_upkeep, "datetime", clock)


class TestRechecks:
    async def test_a_board_gone_for_two_weeks_is_lost_and_looked_for_again(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        CompanyBoardStore().save_match(
            OLD, accepted=True, evidence="e", website="https://acme.test"
        )
        web = use(monkeypatch, ACME_SITE)
        for day in (0, 2, 7, 9):
            at(monkeypatch, START + day * DAY)
            await collect(monkeypatch, 404)
        assert (rows(), web.asked) == ({OLD.key: "active"}, [])
        at(monkeypatch, START + 14 * DAY)
        await collect(monkeypatch, 404)
        assert rows() == {OLD.key: "lost", "lever:acme": "active"}
        asked = len(web.asked)
        await collect(monkeypatch, 200)
        assert len(web.asked) == asked  # the company has a board again

    @pytest.mark.parametrize("status", [503, 429, 302])
    async def test_other_failures_do_not_count(
        self, monkeypatch: pytest.MonkeyPatch, status: int
    ) -> None:
        use(monkeypatch, {})
        for day in (0, 5, 10, 14, 20):
            at(monkeypatch, START + day * DAY)
            await collect(monkeypatch, status)
        assert rows() == {OLD.key: "active"}

    async def test_the_switch_stops_rechecks(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings.sources, "board_finder_enabled", False)
        for day in (0, 5, 10, 14, 20):
            at(monkeypatch, START + day * DAY)
            await collect(monkeypatch, 404)
        assert rows() == {OLD.key: "active"}

    async def test_a_broken_table_does_not_stop_collection(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(board_upkeep, "CompanyBoardStore", lambda: 1 / 0)
        assert (await collect(monkeypatch, 200))["yield_map"] == {OLD.key: 0}


STARTUPS = [
    {"company": "Acme", "website": "https://acme.test"},
    {"company": "Other", "website": "https://other.test"},
]


class TestFundingNews:
    async def test_a_startup_with_a_board_is_saved_and_not_crawled(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        use(monkeypatch, ACME_SITE)
        assert await board_upkeep.startups_without_board(STARTUPS) == STARTUPS[1:]
        assert rows() == {"lever:acme": "active"}
        web = use(monkeypatch, {})
        assert await board_upkeep.startups_without_board(STARTUPS[:1]) == []
        assert web.asked == []  # known by now

    async def test_the_agent_sends_its_startups_through_the_finder(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        news = {"title": "Acme raises", "content": "See https://acme.ai/ and https://plain.ai/"}
        client = SimpleNamespace(search=lambda **_: {"results": [news]})
        monkeypatch.setattr("tavily.TavilyClient", lambda api_key: client)
        monkeypatch.setattr(settings.sources, "tavily_api_key", "test")
        board = {"https://acme.ai": link("https://jobs.lever.co/acme")}
        use(monkeypatch, {**board, LV_FEED.format("acme"): lv_feed("Berlin")})
        probed: list[str] = []

        async def probe(self: object, fetcher: object, company: dict[str, str]) -> list[RawJob]:
            probed.append(company["company"])
            return []

        agent = funding_news_agent.FundingNewsDeepDiscoveryAgent()
        monkeypatch.setattr(type(agent), "_probe_careers", probe)
        await agent.execute({"queries": ["q"], "seen_domains": set()}, {})
        assert probed == ["Plain"]
        [row] = CompanyBoardStore().rows()
        assert (row["name"], bool(row["is_startup"])) == ("acme", True)

    async def test_switched_off_or_broken_changes_nothing(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(board_upkeep, "save_findings", lambda _: 1 / 0)
        use(monkeypatch, ACME_SITE)
        assert await board_upkeep.startups_without_board(STARTUPS) == STARTUPS
        monkeypatch.setattr(settings.sources, "board_finder_enabled", False)
        web = use(monkeypatch, ACME_SITE)
        assert await board_upkeep.startups_without_board(STARTUPS) == STARTUPS
        assert web.asked == []


class TestWebsites:
    @pytest.mark.parametrize(
        ("company", "urls", "website"),
        [
            ("Acme", ["https://uk.linkedin.com/acme", "https://jobs.acme.co.uk/x"], "acme.co.uk"),
            ("Acme AI", ["https://www.acme.ai/careers"], "acme.ai"),
            ("Gradient Labs", ["https://gradient-labs.ai"], "gradient-labs.ai"),
            ("Acme", ["https://acmehealth.com", "https://acme.medium.com/"], ""),
            ("Acme", ["", "http://localhost/", "https://com/"], ""),
        ],
    )
    def test_only_the_companys_own_domain_counts(
        self, company: str, urls: list[str], website: str
    ) -> None:
        assert company_sites.pick_website(company, urls) == (website and f"https://{website}")

    async def test_searches_are_limited_reported_and_marked_uncertain(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(settings.sources, "tavily_daily_quota", 2)

        def search(query: str) -> list[str]:
            if "Broken" in query:
                raise RuntimeError("quota")
            return ["https://acme.com/jobs"]

        sites = [CompanySite(n) for n in ("Acme", "Broken", "Late")]
        with collect_fetches() as log:
            done = await company_sites.add_websites(
                [*sites, CompanySite("Has", "https://h")], search
            )
        assert [(s.website, s.certain) for s in done] == [
            ("https://acme.com", False),
            ("", True),
            ("", True),
            ("https://h", True),
        ]
        assert log == [("ok", ""), ("failed", "tavily RuntimeError")]

    def test_no_key_means_no_search(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings.sources, "tavily_api_key", "")
        assert company_sites.tavily_search() is None

    def test_agencies(self) -> None:
        assert company_sites.is_agency("Harnham - Data & Analytics Recruitment")
        assert company_sites.is_agency("Understanding Recruitment Ltd")
        assert not company_sites.is_agency("Apollo Research")
        assert not company_sites.is_agency("Cordial Foods")


def store_jobs(*jobs: tuple[str, str, str]) -> None:
    """(company, source, url)"""
    with postgres.get_sync_engine().begin() as conn:
        for n, (company, source, url) in enumerate(jobs):
            conn.execute(
                text(
                    "INSERT INTO jobs (job_id, dedup_hash, run_id, title, company, source, url)"
                    " VALUES (:n, :n, 'r', 'ML Engineer', :c, :s, :u)"
                ),
                {"n": str(n), "c": company, "s": source, "u": url},
            )


class TestCommand:
    async def test_companies_come_from_stored_jobs(
        self, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
    ) -> None:
        store_jobs(
            ("Nowhere", "reed", "https://www.reed.co.uk/jobs/1"),
            ("Nowhere Ltd", "reed", "https://www.reed.co.uk/jobs/2"),
            ("Acme", "career_pages", "https://acme.test/jobs/1"),
            ("Harnham", "reed", "https://www.reed.co.uk/jobs/3"),
            ("Unknown Startup", "wellfound", "https://wellfound.com/1"),
            ("Boarded", "reed", "https://www.reed.co.uk/jobs/4"),
        )
        CompanyBoardStore().save_match(
            Board("lever", "boarded", "Boarded"), accepted=True, evidence="", website=""
        )
        use(monkeypatch, ACME_SITE)
        printed = await self.run()
        for line in (
            "found      Acme: lever:acme",
            "already read through a board: 1",
            "agencies left out: 1",
            "No website known, not checked: 1",
            "Companies checked: 1",
            "boards found: 1",
            "Boards accepted: 1",
        ):
            assert line in printed
        assert rows() == {"lever:boarded": "active"}  # nothing is stored without --save

    @staticmethod
    async def run(*argv: str, limit: int = 50) -> str:
        parsed: list[Any] = []
        original: Callable[..., Any] = find_boards.run
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(find_boards, "run", lambda args: parsed.append(args))
            patch.setattr(find_boards.asyncio, "run", lambda _: "")
            find_boards.main([*argv, "--limit", str(limit)])
        return str(await original(parsed[0]))

    async def test_companies_come_from_a_file_and_are_saved(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
    ) -> None:
        path = tmp_path / "companies.csv"
        path.write_text(
            "\ufeffCompany,Website\nAcme,acme.test\n\nAcme Ltd,\nMaybe,https://maybe.test\nNone\n",
            encoding="utf-8",
        )
        maybe = {
            "https://maybe.test": link("https://jobs.lever.co/maybe-health"),
            LV_FEED.format("maybe-health"): lv_feed("London"),
        }
        use(monkeypatch, {**ACME_SITE, **maybe})
        printed = await self.run("--file", str(path), "--save")
        assert "pending    Maybe: lever:maybe-health" in printed
        assert "No website known, not checked: 1" in printed
        assert rows() == {"lever:acme": "active", "lever:maybe-health": "pending"}

    async def test_search_needs_a_key(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(settings.sources, "tavily_api_key", "")
        with pytest.raises(SystemExit, match="TAVILY_API_KEY"):
            await self.run("--search")

    async def test_search_fills_in_the_website(self, monkeypatch: pytest.MonkeyPatch) -> None:
        store_jobs(("Acme", "reed", "https://www.reed.co.uk/jobs/1"))
        reply = {"results": [{"url": "https://acme.com/careers"}]}
        client = SimpleNamespace(search=lambda **_: reply)
        monkeypatch.setattr("tavily.TavilyClient", lambda api_key: client)
        monkeypatch.setattr(settings.sources, "tavily_api_key", "test")
        pages = {"https://acme.com": ACME_SITE["https://acme.test"]}
        use(monkeypatch, {**pages, LV_FEED.format("acme"): lv_feed("London")})
        assert "lever:acme" in await self.run("--search")
