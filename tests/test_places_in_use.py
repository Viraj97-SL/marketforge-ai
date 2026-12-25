"""Jobs abroad stay out of collection, analysis and the API (SPEC-004)."""

from __future__ import annotations

import asyncio
from collections.abc import Iterator
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from marketforge.agents.data_collection import lead_agent as collection
from marketforge.agents.data_collection.persistence import SaveResult
from marketforge.agents.market_analysis.lead_agent import GeographicDistributionAgent
from marketforge.config.settings import settings
from marketforge.memory import postgres
from marketforge.models.job import RawJob

PLACES = ["London", "EC1N2NS", "N10AA", "G21AL", "Saltley", "Germany", "Spain", "UK", "Surrey"]


def _job(job_id: str, place: str) -> RawJob:
    return RawJob(
        job_id=job_id, title="ML Engineer", company=job_id, location=place, url="",
        source="reed", description="x",
    )  # fmt: skip


@pytest.fixture
def stored_places(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    monkeypatch.setattr(settings, "database_url_sync", f"sqlite:///{tmp_path / 'p.db'}")
    monkeypatch.setattr(postgres, "_sync_engine", None)
    postgres.init_database()
    for i, place in enumerate(PLACES):
        postgres.JobStore().upsert_job(_job(f"p{i}", place), "run")
    yield
    postgres.get_sync_engine().dispose()


@pytest.fixture
def client(stored_places: None, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    import api.main as api

    monkeypatch.setattr(api.cache, "get", lambda key: None)
    monkeypatch.setattr(api.cache, "set", lambda *a, **k: None)
    return TestClient(api.app)


def test_cities_merge_postcodes_and_leave_out_regions_and_abroad(client: TestClient) -> None:
    body = client.get("/api/v1/market/cities").json()
    assert body["cities"] == [
        {"city": "London", "job_count": 3},
        {"city": "Glasgow", "job_count": 1},
        {"city": "Birmingham", "job_count": 1},
    ]
    assert body["jobs_with_city"] == 5


def test_job_list_and_its_total_leave_out_jobs_abroad(client: TestClient) -> None:
    body = client.get("/api/v1/jobs", params={"source": "reed"}).json()
    assert body["total"] == 7
    assert {j["location"] for j in body["jobs"]} == set(PLACES) - {"Germany", "Spain"}


def test_weekly_city_counts_use_the_same_rules(stored_places: None) -> None:
    week = str(date.today() - timedelta(days=date.today().weekday()))
    result = asyncio.run(GeographicDistributionAgent().execute({"week_start": week}, {}))
    assert result["city_counts"] == {"London": 3, "Other": 2, "Glasgow": 1, "Birmingham": 1}


def test_jobs_abroad_are_neither_saved_nor_refreshed(monkeypatch: pytest.MonkeyPatch) -> None:
    found = [_job(p, p) for p in ("London", "Germany")]
    passed: dict[str, Any] = {}

    class Source:
        async def run(self, context: dict[str, Any]) -> dict[str, Any]:
            return {"jobs": found}

    class Dedup:
        async def run(self, context: dict[str, Any]) -> dict[str, Any]:
            return {"deduped_jobs": context["raw_jobs"], "dedup_report": {}}

    def save(raw: list[RawJob], new: list[RawJob], run_id: str) -> SaveResult:
        passed.update(raw=[j.location for j in raw], new=[j.location for j in new])
        return SaveResult(refreshed=0, saved=1, failed=0)

    lead = object.__new__(collection.DataCollectionLeadAgent)
    lead._sub_agents, lead._dedup_agent = {"reed": Source()}, Dedup()
    monkeypatch.setattr(collection, "save_collection", save)
    asyncio.run(lead.execute({"active_agents": ["reed"], "top_role_categories": []}, {}))
    assert passed == {"raw": ["London"], "new": ["London"]}
