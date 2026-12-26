"""Only single job adverts in the UK are collected and shown (SPEC-004)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from marketforge.agents.data_collection.additional_agents import wellfound_place
from marketforge.agents.data_collection.gate import uk_adverts
from marketforge.config.settings import settings
from marketforge.connectors.adverts import is_single_advert, shown_jobs
from marketforge.memory import postgres
from marketforge.models.job import RawJob

# Real addresses stored in December 2026.
ADVERTS = [
    ("recruiter_boards", "https://www.xcede.com/jobs/ai-engineer-31811460"),
    ("recruiter_boards", "https://www.harnham.com/job/e1aeb1da-data-scientist-london-2"),
    ("recruiter_boards", "https://www.harnham.com?p=196910"),
    ("recruiter_boards", "https://app.otta.com/jobs/neW-OBja"),
    ("wellfound", "https://wellfound.com/jobs/4020369-staff-data-scientist"),
    ("specialist_boards", "https://www.totaljobs.com/job/data-scientist/jacobs-job106983456"),
    ("ats_direct", "https://example.com/careers"),
    ("recruiter_boards", "https://unknown.example/1"),
]
OTHER_PAGES = [
    ("recruiter_boards", "https://www.xcede.com/jobs"),
    ("recruiter_boards", "https://www.xcede.com/specialism/data-engineering"),
    ("recruiter_boards", "https://www.xcede.com/consultants/someone"),
    ("recruiter_boards", "https://www.harnham.com/"),
    ("recruiter_boards", "https://www.harnham.com/how-to-become-a-data-scientist"),
    ("recruiter_boards", "https://cord.co/u/22797-scalexp"),
    ("recruiter_boards", "https://cord.co/search/jobs/python-developer"),
    ("recruiter_boards", "https://companies.cord.co/product-updates/x/tagging-update"),
    ("wellfound", "https://wellfound.com/role/l/ai-engineer/greater-london?page=4"),
    ("wellfound", "https://wellfound.com/company/palcode-ai/jobs"),
    ("wellfound", "https://wellfound.com/company/gyana"),
    ("specialist_boards", "https://www.cwjobs.co.uk/jobs/machine-learning"),
]


def _job(n: int, source: str, url: str, place: str = "London", **pay: Any) -> RawJob:
    return RawJob(
        job_id=f"j{n}", title=f"ML Engineer {n}", company=f"Co {n}", location=place, url=url,
        source=source, description="x", **pay,
    )  # fmt: skip


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    monkeypatch.setattr(settings, "database_url_sync", f"sqlite:///{tmp_path / 'a.db'}")
    monkeypatch.setattr(postgres, "_sync_engine", None)
    postgres.init_database()
    yield postgres.get_sync_engine()
    postgres.get_sync_engine().dispose()


@pytest.fixture
def client(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    import api.main as api

    monkeypatch.setattr(api.cache, "get", lambda key: None)
    monkeypatch.setattr(api.cache, "set", lambda *a, **k: None)
    return TestClient(api.app)


def _store(*jobs: RawJob) -> None:
    for job in jobs:
        postgres.JobStore().upsert_job(job, "run")


@pytest.mark.parametrize(("source", "url"), ADVERTS)
def test_an_advert_is_kept(source: str, url: str) -> None:
    assert is_single_advert(source, url)


@pytest.mark.parametrize(("source", "url"), OTHER_PAGES)
def test_a_list_profile_or_article_is_not_an_advert(source: str, url: str) -> None:
    assert not is_single_advert(source, url)


def test_sql_and_python_agree(engine: Engine) -> None:
    pages = ADVERTS + OTHER_PAGES
    _store(*(_job(n, source, url) for n, (source, url) in enumerate(pages)))
    with engine.connect() as conn:
        shown = set(conn.execute(text(f"SELECT url FROM {shown_jobs(True)} j")).scalars())
    assert shown == {url for _, url in ADVERTS}


def test_sql_patterns_work_on_the_production_database(db: tuple[Engine, str]) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        for n, (source, url) in enumerate(ADVERTS + OTHER_PAGES):
            conn.execute(
                text(
                    f"INSERT INTO {prefix}jobs (job_id, title, company, location, source, url,"
                    " dedup_hash, run_id) VALUES (:id, 't', 'c', 'UK', :source, :url, :id, 'r')"
                ),
                {"id": str(n), "source": source, "url": url},
            )
        shown = conn.execute(text(f"SELECT url FROM {shown_jobs(not prefix)} j")).scalars()
        assert set(shown) == {url for _, url in ADVERTS}


def test_job_list_total_and_health_leave_out_other_pages(client: TestClient) -> None:
    _store(_job(1, *ADVERTS[0]), _job(2, *OTHER_PAGES[1]))
    body = client.get("/api/v1/jobs").json()
    assert (body["total"], [j["job_id"] for j in body["jobs"]]) == (1, ["j1"])
    assert client.get("/api/v1/health").json()["jobs_total"] == 1


@pytest.mark.parametrize(
    ("low", "high", "shown"),
    [
        (550, 700, (None, None)),  # a day rate
        (0, 0, (None, None)),
        (10_000, 100_000, (None, None)),
        (50_000, 800_000, (None, None)),
        (55_000, 70_000, (55_000, 70_000)),
        (55_000, None, (55_000, None)),
        (None, 70_000, (None, 70_000)),
        (None, 700, (None, None)),
    ],
)
def test_job_list_shows_only_yearly_pay(
    client: TestClient, low: float | None, high: float | None, shown: tuple[Any, Any]
) -> None:
    _store(_job(1, "reed", "https://reed.test/1", salary_min=low, salary_max=high))
    [job] = client.get("/api/v1/jobs").json()["jobs"]
    assert (job["salary_min"], job["salary_max"]) == shown


@pytest.mark.parametrize(
    ("title", "place"),
    [
        ("Staff Data Scientist at Marshmallow • London - Wellfound", "London"),
        ("MLOps Engineer at Entarian • Virginia | Wellfound", "Virginia"),
        ("AI Engineer • LLMs at Codemind • Cheyenne • Remote (Work from Home) | Wellfound",
         "Cheyenne • Remote (Work from Home)"),
        ("Full Stack Engineer • AI & Creative Systems at Particle6 - Wellfound", None),
        ("AI Product Engineer (Agents) at V7 - Wellfound", None),
    ],
)  # fmt: skip
def test_wellfound_title_gives_the_place(title: str, place: str | None) -> None:
    assert wellfound_place(title) == place


def test_gate_keeps_uk_adverts_only() -> None:
    wellfound = "https://wellfound.com/jobs/1-x"
    jobs = [
        _job(1, *ADVERTS[0]),
        _job(2, *OTHER_PAGES[0]),
        _job(3, "reed", "https://reed.test/3", "Germany"),
        # Wellfound is worldwide, so a place there must be known to be in the UK.
        _job(4, "wellfound", wellfound, "Virginia"),
        _job(5, "wellfound", wellfound, "Paris • London"),
        _job(6, "wellfound", wellfound, "UK"),
        _job(7, "wellfound", wellfound, "Remote • Remote (Work from Home)"),
        _job(8, "reed", "https://reed.test/8", "Didcot"),
    ]
    assert [j.job_id for j in uk_adverts(jobs)] == ["j1", "j5", "j6", "j7", "j8"]


@pytest.mark.parametrize(
    ("place", "kept"),
    [
        *((p, True) for p in ("Croydon", "Luton", "St Albans", "Surrey", "Hertfordshire")),
        *((p, False) for p in ("New Hampshire", "Lehi", "San Diego", "Dublin")),
    ],
)
def test_wellfound_place_outside_the_big_cities(place: str, kept: bool) -> None:
    job = _job(1, "wellfound", "https://wellfound.com/jobs/1-x", place)
    assert bool(uk_adverts([job])) is kept


def test_recruiter_address_that_names_another_country() -> None:
    """The stored place can be the recruiter's own office. Two US adverts said "London, UK"."""
    base = "https://www.harnham.com/job/1-ml-engineer"
    jobs = [
        _job(1, "recruiter_boards", f"{base}-ml-platform-usa/", "UK"),
        _job(2, "recruiter_boards", f"{base}-london-2/", "UK"),
        _job(3, "recruiter_boards", f"{base}-usa/", "London, UK"),
        _job(4, "recruiter_boards", f"{base}-fully-remote-usa/", "Remote"),
    ]
    assert [j.job_id for j in uk_adverts(jobs)] == ["j2"]


def test_a_place_learned_later_replaces_the_general_one(engine: Engine) -> None:
    for place in ("UK", "Leeds", "Bath"):
        _store(_job(1, *ADVERTS[4], place))
    with engine.connect() as conn:
        assert conn.execute(text("SELECT location FROM jobs")).scalar() == "Leeds"


def test_skill_pairs_and_research_topics_leave_out_other_pages(
    client: TestClient, engine: Engine
) -> None:
    from marketforge.research import store

    store_skills = postgres.JobStore().upsert_skills
    adverts = [_job(n, "reed", "") for n in range(store.MIN_ADVERTS)]
    pages = [_job(100 + n, *OTHER_PAGES[1]) for n in range(3)]
    _store(*adverts, *pages)
    topic = next(iter(store.TOPICS))
    for job in adverts + pages:
        store_skills(job.job_id, [(s, "tool", "gate1", 1.0) for s in (topic, "SQL")])
    body = client.get("/api/v1/market/skill-matrix").json()
    assert {count for row in body["matrix"] for count in row} == {store.MIN_ADVERTS}
    with engine.connect() as conn:
        assert store.demand(conn) == {topic: store.MIN_ADVERTS}


async def test_the_production_graph_uses_the_gate(monkeypatch: pytest.MonkeyPatch) -> None:
    from marketforge.agents.graphs import data_collection as graph

    class Source:
        async def run(self, context: dict[str, Any]) -> dict[str, Any]:
            return {"jobs": [_job(1, *ADVERTS[0]), _job(2, "reed", "", "Germany")]}

    monkeypatch.setitem(graph._SCRAPER_FACTORY, "reed", Source)
    result = await graph.run_scraper({"source_name": "reed"})
    assert [j.job_id for j in result["raw_jobs"]] == ["j1"]
    assert result["source_counts"] == {"reed": 1}


TABLE_IN_CODE = re.compile(r"""["'](?:market\.)?jobs["']""")


@pytest.mark.parametrize(
    "path",
    ["api/main.py", "src/marketforge/cv/ats_scorer.py", "src/marketforge/cv/gap_analyser.py",
     "src/marketforge/agents/market_analysis/lead_agent.py",
     "src/marketforge/agents/graphs/market_analysis.py", "src/marketforge/research/store.py"],
)  # fmt: skip
def test_published_figures_do_not_read_the_raw_table(path: str) -> None:
    code = (Path(__file__).parents[2] / path).read_text(encoding="utf-8")
    used = [line for line in code.splitlines() if TABLE_IN_CODE.search(line) and "sqlite" in line]
    assert not used
    assert "_t('jobs')" not in code and '_t("jobs")' not in code
