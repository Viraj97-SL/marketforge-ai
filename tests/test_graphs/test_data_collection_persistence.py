"""
SPEC-001 FR-6, FR-7, FR-9 and FR-10 through the graph production runs.

Runs on SQLite, and also on PostgreSQL when TEST_POSTGRES_URL is set (CI sets
it). The PostgreSQL test empties its tables, so never point it at real data.
"""

from __future__ import annotations

import os

import httpx
import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine, make_url

from marketforge.agents.data_collection import additional_agents as agents
from marketforge.agents.graphs import data_collection as graph
from marketforge.connectors.ats import Board
from marketforge.memory import postgres as pg
from marketforge.models.job import RawJob

OLD = "2026-01-01T00:00:00"
TABLES = ("job_skills", "jobs", "seen_jobs", "agent_state", "alert_log", "company_boards")


def job(job_id: str = "sb_new", title: str = "Machine Learning Engineer") -> RawJob:
    return RawJob(
        job_id=job_id,
        title=title,
        company="Acme",
        location="London",
        url="https://x.test/1",
        source="reed",
        description="PyTorch models",
    )


@pytest.fixture(params=["sqlite", "postgresql"])
def db(request, tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'graph.db'}"
    if request.param == "postgresql":
        url = os.environ.get("TEST_POSTGRES_URL", "")
        if not url:
            pytest.skip("TEST_POSTGRES_URL is not set")
        target = make_url(url)
        if target.host not in ("localhost", "127.0.0.1") or not (target.database or "").endswith(
            "_test"
        ):
            pytest.fail("TEST_POSTGRES_URL must be a local database whose name ends in _test")
    engine = create_engine(url)
    monkeypatch.setattr(pg, "get_sync_engine", lambda: engine)
    monkeypatch.setattr(graph, "get_sync_engine", lambda: engine, raising=False)
    pg.init_database()
    prefix = "" if request.param == "sqlite" else "market."
    with engine.begin() as conn:
        for table in TABLES:
            conn.execute(text(f"DELETE FROM {prefix}{table}"))
    yield engine, prefix
    engine.dispose()


async def run_graph(monkeypatch, jobs):
    """One run of the compiled production graph with a single fake source."""

    class FakeSource:
        async def run(self, context):
            return {"jobs": jobs}

    monkeypatch.setattr(graph, "_SCRAPER_FACTORY", {"reed": FakeSource})
    monkeypatch.setattr(graph, "_ALL_SOURCES", ["reed"])
    app = graph.build_data_collection_graph().compile()
    return await app.ainvoke({"run_id": "t"})


def rows(db, sql):
    engine, prefix = db
    with engine.connect() as conn:
        return conn.execute(text(sql.format(p=prefix))).fetchall()


async def test_reseen_job_with_an_old_style_id_is_refreshed_not_duplicated(db, monkeypatch):
    engine, prefix = db
    old = job("sb_123456789")
    pg.JobStore().upsert_job(old, "old")
    pg.DedupStore().mark_seen(old.dedup_hash, old.job_id, old.title, old.company, old.source)
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE {prefix}jobs SET scraped_at = '{OLD}'"))

    await run_graph(monkeypatch, [job("sb_new")])

    [(job_id, scraped_at)] = rows(db, "SELECT job_id, scraped_at FROM {p}jobs")
    assert job_id == "sb_123456789"
    assert str(scraped_at) > "2026-06"


async def test_expired_dedup_entry_does_not_create_a_second_row(db, monkeypatch):
    pg.JobStore().upsert_job(job("sb_123456789"), "old")  # stored, but no seen_jobs entry
    await run_graph(monkeypatch, [job("sb_new")])
    assert len(rows(db, "SELECT 1 FROM {p}jobs")) == 1


async def test_failed_write_is_retried_next_run(db, monkeypatch):
    with monkeypatch.context() as broken:

        def fail(*args):
            raise RuntimeError("database is down")

        broken.setattr(pg.JobStore, "upsert_job", fail)
        await run_graph(broken, [job()])
    assert rows(db, "SELECT 1 FROM {p}jobs") == []

    await run_graph(monkeypatch, [job()])
    assert len(rows(db, "SELECT 1 FROM {p}jobs")) == 1


async def test_sharp_drop_writes_one_alert_and_old_disabled_source_runs(db, monkeypatch):
    store = pg.AgentStateStore()
    state = store.load("data_collection_lead_v1", "data_collection")
    store.save(
        {
            **state,
            "adaptive_params": {
                "source_yields": {"reed": [50, 48, 52]},
                "disabled_sources": ["reed"],
            },
        }
    )

    await run_graph(monkeypatch, [job()])

    [(severity, message)] = rows(db, "SELECT severity, message FROM {p}alert_log")
    assert severity == 2
    assert "reed returned 1 jobs" in message
    health = store.load("data_collection_lead_v1", "data_collection")["adaptive_params"]
    assert health["source_health"]["reed"]["status"] == "ok"


GREENHOUSE_COPY = {
    "id": 7,
    "title": "Machine Learning Engineer",
    "location": {"name": "London, UK"},
    "absolute_url": "https://job-boards.greenhouse.io/cleo/jobs/7",
}
ASHBY_COPY = {
    "id": "a-7",
    "title": "Machine Learning Engineer",
    "location": "London",
    "address": {"postalAddress": {"addressCountry": "United Kingdom"}},
    "jobUrl": "https://jobs.ashbyhq.com/cleo-2/a-7",
}


async def test_job_on_both_of_a_companys_boards_is_stored_once(
    db: tuple[Engine, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """SPEC-003 AC-3. The two boards word the location differently, as real ones do."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request.url.host)
        posting = ASHBY_COPY if "ashby" in request.url.host else GREENHOUSE_COPY
        return httpx.Response(200, json={"jobs": [posting]})

    boards = (Board("greenhouse", "cleo", "Cleo"), Board("ashby", "cleo-2", "Cleo"))
    monkeypatch.setattr(agents, "BOARDS", boards)
    monkeypatch.setattr(agents, "_ATS_TRANSPORT", httpx.MockTransport(handler))
    monkeypatch.setattr(graph, "_SCRAPER_FACTORY", {"ats_direct": agents.ATSDirectDeepAgent})
    monkeypatch.setattr(graph, "_ALL_SOURCES", ["ats_direct"])
    app = graph.build_data_collection_graph().compile()

    for _ in range(2):  # and the next run does not add the second copy
        await app.ainvoke({"run_id": "t"})

    assert sorted(set(seen)) == ["api.ashbyhq.com", "boards-api.greenhouse.io"]
    assert [row[0] for row in rows(db, "SELECT job_id FROM {p}jobs")] == ["gh_7"]
