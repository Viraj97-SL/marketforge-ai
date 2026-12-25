"""SPEC-003 FR-2: a company whose board we read is not crawled as well."""

from __future__ import annotations

from urllib.parse import urlparse

import pytest

from marketforge.agents.data_collection.additional_agents import CareerPagesDeepCrawlerAgent
from marketforge.connectors.ats import BOARDS, has_board

SEEDS = CareerPagesDeepCrawlerAgent._SEED_COMPANIES


@pytest.mark.parametrize("company", [c["company"] for c in SEEDS])
def test_no_crawled_company_has_a_board(company: str) -> None:
    assert not has_board(company)


def test_pages_that_were_dead_are_gone() -> None:
    hosts = {urlparse(c["careers_url"]).hostname.removeprefix("www.") for c in SEEDS}
    dead = {"conjecture.dev", "humanloop.com", "mindfoundry.ai", "causaly.com", "seldon.io"}
    assert not hosts & dead


def test_companies_without_a_board_are_still_crawled() -> None:
    assert {"Darktrace", "Featurespace", "BenevolentAI", "Monolith AI"} <= {
        c["company"] for c in SEEDS
    }


@pytest.mark.parametrize(
    "name",
    [
        *sorted({b.company for b in BOARDS}),
        "cleo",
        "Cleo Ltd",
        "Poly AI",
        "Eleven Labs",
        "Reka AI",
        "Poolside AI",
        "Faculty AI",
        "Exscientia",
    ],
)
def test_board_is_found_under_the_names_a_company_uses(name: str) -> None:
    assert has_board(name)


@pytest.mark.parametrize(
    "name", ["Cleopatra", "Scale", "Monolith AI", "Signal", "Cohere Health", "Oxa Labs", "", "Ltd"]
)
def test_similar_names_are_not_confused(name: str) -> None:
    assert not has_board(name)


async def test_watchlist_companies_with_a_board_are_dropped_too() -> None:
    watchlist = [
        {"company": "Wayve", "careers_url": "https://wayve.test/careers"},
        {"company": "New Startup", "careers_url": "https://new.test/careers"},
    ]
    plan = await CareerPagesDeepCrawlerAgent().plan({"watchlist": watchlist}, {})
    names = [c["company"] for c in plan["watchlist"]]
    assert "New Startup" in names
    assert not [n for n in names if has_board(n)]
