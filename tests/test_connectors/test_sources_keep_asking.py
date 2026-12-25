"""A source must not teach itself to stop asking (SPEC-001)."""

from __future__ import annotations

import asyncio
from typing import Any

import httpx
import pytest
import respx

from marketforge.agents.data_collection import adzuna_agent
from marketforge.agents.data_collection.adzuna_agent import AdzunaConnector, AdzunaDeepScoutAgent
from marketforge.agents.data_collection.recruiter_agent import _AGENCIES, RecruiterBoardsDeepAgent
from marketforge.agents.data_collection.source_health import (
    Outcome,
    classify,
    collect_fetches,
)
from marketforge.config.settings import settings

URL = "https://api.adzuna.com"


def _advert(number: int, **extra: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "title": f"ML Engineer {number}",
        "company": {"display_name": f"Co {number}"},
        "location": {"display_name": "Reigate, Surrey"},
        "description": "PyTorch",
        "salary_min": 50_000,
        "salary_max": 60_000,
        "redirect_url": f"https://x/{number}",
        **extra,
    }


def _pages(*sizes: int) -> list[httpx.Response]:
    return [
        httpx.Response(200, json={"results": [_advert(page * 100 + i) for i in range(size)]})
        for page, size in enumerate(sizes)
    ]


@pytest.fixture
def keys(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.sources, "adzuna_app_id", "id")
    monkeypatch.setattr(settings.sources, "adzuna_app_key", "key")
    monkeypatch.setattr(adzuna_agent, "_PACE_S", 0.0)


@respx.mock
def test_adzuna_searches_titles_for_every_role_whatever_it_learned_before(keys: None) -> None:
    route = respx.get(url__startswith=URL).mock(return_value=httpx.Response(200, json={}))
    agent = AdzunaDeepScoutAgent()
    old = {"adaptive_params": {"pruned_queries": [f"{r} London" for r in adzuna_agent._BASE_ROLES]}}
    plan = asyncio.run(agent.plan({}, old))
    asyncio.run(agent.execute(plan, old))
    asked = [call.request.url.params for call in route.calls]
    assert [p["title_only"] for p in asked] == adzuna_agent._BASE_ROLES
    assert all("what" not in p and "where" not in p for p in asked)


@respx.mock
def test_adzuna_reads_pages_until_one_is_not_full() -> None:
    route = respx.get(url__startswith=URL).mock(side_effect=_pages(50, 7))
    jobs = asyncio.run(AdzunaConnector(pace_s=0).search(["ML Engineer"], max_per_query=200))
    assert len(jobs) == 57
    assert [call.request.url.path[-2:] for call in route.calls] == ["/1", "/2"]


@respx.mock
def test_adzuna_keeps_the_pages_it_read_before_an_error() -> None:
    respx.get(url__startswith=URL).mock(side_effect=[*_pages(50), httpx.Response(429)])
    with collect_fetches() as fetches:
        jobs = asyncio.run(AdzunaConnector(pace_s=0).search(["ML Engineer"], max_per_query=200))
    assert len(jobs) == 50
    assert classify(len(jobs), fetches).status == "partial"


@pytest.mark.parametrize("flag", ["1", 1])
@respx.mock
def test_pay_guessed_by_adzuna_is_left_out(flag: object) -> None:
    results = [_advert(1, salary_is_predicted=flag), _advert(2, salary_is_predicted="0")]
    respx.get(url__startswith=URL).mock(return_value=httpx.Response(200, json={"results": results}))
    guessed, stated = asyncio.run(AdzunaConnector(pace_s=0).search(["ML Engineer"]))
    assert (guessed.salary_min, guessed.salary_max) == (None, None)
    assert (stated.salary_min, stated.salary_max) == (50_000, 60_000)


def test_every_recruiter_is_searched_whatever_its_old_score() -> None:
    old = {"adaptive_params": {"agency_quality_scores": {a["name"]: 0.0 for a in _AGENCIES}}}
    plan = asyncio.run(RecruiterBoardsDeepAgent().plan({}, old))
    assert plan["agencies"] == _AGENCIES


def test_a_recruiter_advert_without_a_place_is_not_london() -> None:
    advert = {"url": "https://x/1", "title": "Machine Learning Engineer", "content": "PyTorch"}
    job = RecruiterBoardsDeepAgent()._parse_result(advert, "Harnham")
    assert job is not None
    assert job.location == "UK"


def test_a_source_that_asked_nothing_has_failed() -> None:
    assert classify(0, []) == Outcome("failed", "made no requests")
