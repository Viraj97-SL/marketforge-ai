"""
One messy collection week, and everything that is published from it.

`published_before.json` was written by running this file on commit 71e7798, the
last one before SPEC-004. An earlier recording, from bb57e0f, was replaced
because pay that Adzuna guessed and unstated recruiter locations changed on
`main` in between:

    python -m tests.test_memory.published_scenario

Do not run it again to make a test pass. A difference means that a published
figure moved, which SPEC-004 allows only with a visible method change.
"""

from __future__ import annotations

import asyncio
import json
import re
import uuid
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

from sqlalchemy import Engine, create_engine, text

from marketforge.agents.data_collection.adzuna_agent import AdzunaConnector
from marketforge.agents.data_collection.dedup_agent import DeduplicationCoordinatorAgent
from marketforge.agents.data_collection.recruiter_agent import RecruiterBoardsDeepAgent
from marketforge.agents.data_collection.reed_agent import ReedConnector
from marketforge.agents.data_collection.specialist_boards_agent import SpecialistBoardsDeepAgent
from marketforge.agents.graphs import data_collection as graph
from marketforge.agents.market_analysis import lead_agent as analysis
from marketforge.connectors.ats import Board, parse_board
from marketforge.memory import postgres as pg
from marketforge.models.job import RawJob

GOLDEN = Path(__file__).with_name("published_before.json")
TABLES = (
    "job_skills",
    "jobs",
    "seen_jobs",
    "agent_state",
    "alert_log",
    "weekly_snapshots",
    "salary_history",
    "skill_trends",
    "skill_cooccurrence",
)
# The columns that existed before SPEC-004, without times.
JOB_COLUMNS = (
    "job_id, dedup_hash, run_id, title, description, company, location, salary_min, salary_max,"
    " salary_currency, salary_midpoint, work_model, experience_level, role_category, industry,"
    " company_stage, is_startup, offers_sponsorship, citizens_only, degree_required,"
    " equity_offered, flexible_hours, is_uk_headquartered, employee_count_band, url, source,"
    " posted_date, found_by"
)
ENDPOINTS = (
    "jobs?page_size=100",
    "market/snapshot",
    "market/snapshot-history",
    "market/skills",
    "market/roles",
    "market/skill-cooccurrence",
    "market/skill-matrix",
    "market/skill-history?skills=Python,SQL",
    "market/salary",
    "market/salary?role_category=data_scientist",
    "market/salary-histogram",
    "market/trending",
    "market/hiring-velocity",
    "market/cities",
    "market/company-mix",
    "market/sponsorship-by-sector",
    "market/entry-level/skill-shift",
    "market/entry-level/universal-skills",
    "market/entry-level/company-mix",
)

TEXTS = (
    "Salary £60,000 - £75,000 plus car allowance. Python and PyTorch.",
    "Up to £500 budget for your home office. Python, SQL.",
    "£50k life cover and pension. PyTorch, Docker.",
    "Join our $2bn company. Salary £70,000. Python, AWS.",
    "Competitive salary, up to £25,000 relocation. TensorFlow.",
    "£500 per day outside IR35. Hybrid. Python, Kubernetes.",
    "£60k - £80k. Remote. LangChain, Python.",
    "We raised £25 million. Salary: £60,000-70,000. SQL, Spark.",
)
TITLES = ("Machine Learning Engineer", "Data Scientist", "AI Engineer", "MLOps Engineer")


def _adzuna(number: int, **fields: Any) -> dict[str, Any]:
    return {
        "id": str(number),
        "title": TITLES[number % 4],
        "description": TEXTS[number % len(TEXTS)],
        "company": {"display_name": f"Employer {number}"},
        "location": {"display_name": ("London, UK", "Manchester", "Leeds")[number % 3]},
        "created": "2026-12-01T09:00:00Z",
        "redirect_url": f"https://adzuna.test/{number}",
        **fields,
    }


def _reed(number: int, **fields: Any) -> dict[str, Any]:
    return {
        "jobId": 9000 + number,
        "jobTitle": TITLES[number % 4],
        "jobDescription": TEXTS[number % len(TEXTS)],
        "employerName": f"Employer {number}",
        "locationName": ("London, UK", "Manchester", "Leeds")[number % 3],
        "date": "02/12/2026",
        "jobUrl": f"https://reed.test/{number}",
        "minimumSalary": None,
        "maximumSalary": None,
        **fields,
    }


def adzuna_jobs(numbers: range) -> list[RawJob]:
    source = AdzunaConnector()
    flags: tuple[dict[str, Any], ...] = (
        {"salary_min": 41234.5, "salary_max": 41234.5, "salary_is_predicted": "1"},
        {"salary_min": 70000, "salary_max": 80000, "salary_is_predicted": "0"},
        {"salary_min": 52000, "salary_max": 61000},
        {},
    )
    found = [_adzuna(n, **flags[n % 4]) for n in numbers]
    return [source.enrich(source._parse(item)) for item in found]


def reed_jobs(numbers: range) -> list[RawJob]:
    source = ReedConnector()
    pay: tuple[dict[str, Any], ...] = (
        {},
        {"minimumSalary": 55000.0, "maximumSalary": 65000.0},
        {"minimumSalary": 450.0, "maximumSalary": 500.0},
    )
    found = [_reed(n, **pay[n % 3]) for n in numbers]
    return [source.enrich(source._parse(item)) for item in found]


def board_jobs() -> list[RawJob]:
    greenhouse = Board("greenhouse", "acme", "Acme")
    posts = [
        {
            "id": n,
            "title": f"{TITLES[n % 4]} {n}",
            "location": {"name": "London, UK"},
            "content": f"<p>{words}</p>",
            "absolute_url": f"https://boards.greenhouse.io/acme/{n}",
        }
        for n, words in enumerate(TEXTS)
    ]
    ashby = Board("ashby", "beta", "Beta")
    pay = {"compensationType": "Salary", "interval": "1 YEAR", "minValue": 90000}
    listed = [
        {
            "id": f"b{n}",
            "title": f"AI Engineer {code}",
            "location": "London",
            "address": {"postalAddress": {"addressCountry": "United Kingdom"}},
            "jobUrl": f"https://jobs.ashbyhq.com/beta/{n}",
            "descriptionPlain": TEXTS[n],
            "compensation": {
                "summaryComponents": [{**pay, "maxValue": 110000, "currencyCode": code}]
            },
        }
        for n, code in enumerate(("GBP", "USD"))
    ]
    return parse_board(greenhouse, {"jobs": posts}) + parse_board(ashby, {"jobs": listed})


def scraped_jobs() -> list[RawJob]:
    recruiter = RecruiterBoardsDeepAgent()
    found = [
        recruiter._parse_result(
            {"url": f"https://rec.test/{n}", "title": f"NLP Engineer {n} | Agency", "content": c},
            "Agency",
        )
        for n, c in enumerate(TEXTS)
    ]
    cards = "".join(
        f'<div class="job-card"><h3>Data Engineer {n}</h3><a href="https://sb.test/{n}">x</a>'
        f'<span class="company">Board Co {n}</span><span class="salary">{pay}</span></div>'
        for n, pay in enumerate(("£45,000 - £55,000", "£400 per day", "Up to £95k", ""))
    )
    boards = SpecialistBoardsDeepAgent()._parse_board(cards, "https://sb.test", "Board")
    return [job for job in found if job] + boards


def _collect(run_id: str, sources: dict[str, list[RawJob]]) -> None:
    """One run of the production graph. The embedding check needs a download, so it is off."""

    def fake(jobs: list[RawJob]) -> type:
        class Source:
            async def run(self, context: dict[str, Any]) -> dict[str, Any]:
                return {"jobs": jobs}

        return Source

    async def go() -> None:
        await graph.build_data_collection_graph().compile().ainvoke({"run_id": run_id})

    with (
        patch.object(graph, "_SCRAPER_FACTORY", {n: fake(j) for n, j in sources.items()}),
        patch.object(graph, "_ALL_SOURCES", list(sources)),
        patch.object(DeduplicationCoordinatorAgent, "_sbert_dedup", lambda self, jobs: (jobs, 0)),
    ):
        asyncio.run(go())


def collect(engine: Engine, prefix: str) -> None:
    """Two runs. The second sees most jobs again, some of them on another source."""
    _collect("run1", {"reed": reed_jobs(range(24)), "ats_direct": board_jobs()})
    week = date.today() - timedelta(days=date.today().weekday())
    with engine.begin() as conn:
        conn.execute(
            text(f"UPDATE {prefix}jobs SET scraped_at = :then"),
            {"then": f"{week - timedelta(days=3)}T10:00:00"},
        )
    _collect(
        "run2",
        {
            "adzuna": adzuna_jobs(range(12, 48)),
            "reed": reed_jobs(range(18)),
            "ats_direct": board_jobs()[:6],
            "recruiter_boards": scraped_jobs(),
        },
    )
    store = pg.JobStore()
    with engine.connect() as conn:
        found = conn.execute(text(f"SELECT job_id, description FROM {prefix}jobs")).fetchall()
    for job_id, words in found:
        skills = [s for s in ("Python", "SQL", "PyTorch", "Docker") if s in (words or "")]
        store.upsert_skills(job_id, [(s, "tool", "gate1", 1.0) for s in skills])


def analyse() -> None:
    asyncio.run(analysis.MarketAnalystLeadAgent().run({}))


def _plain(value: Any) -> Any:
    """Comparable between databases and days: no times, and booleans as numbers."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, list | tuple):
        return [_plain(v) for v in value]
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return round(value, 4)
    if value is None or isinstance(value, int):
        return value
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return _plain(json.loads(value))
        except ValueError:
            pass
    return re.sub(r"\d{4}-\d\d-\d\d([T ][\d:.+Z]+)?", _recent, str(value))


def _recent(found: re.Match[str]) -> str:
    """Hide today's dates, and keep the fixed ones written above."""
    return found[0] if found[0].startswith("2026-12-0") else "<date>"


def _unordered(value: Any) -> Any:
    """Equal counts come back in any order, and the two databases differ in it."""
    if isinstance(value, dict):
        return {k: _unordered(v) for k, v in value.items()}
    if isinstance(value, list):
        return sorted((_unordered(v) for v in value), key=json.dumps)
    return value


def _rows(engine: Engine, sql: str) -> list[Any]:
    with engine.connect() as conn:
        rows = [_plain(tuple(row)) for row in conn.execute(text(sql))]
    return sorted(rows, key=json.dumps)


def _replies() -> dict[str, Any]:
    from fastapi.testclient import TestClient

    from api.main import app

    # Each round is a new visitor, because the API allows 100 requests a minute for each.
    visitor = {"X-Forwarded-For": f"test-{uuid.uuid4()}"}
    client = TestClient(app, raise_server_exceptions=False, headers=visitor)
    replies = {}
    for path in ENDPOINTS:
        answer = client.get(f"/api/v1/{path}")
        body = _unordered(_plain(answer.json())) if answer.status_code == 200 else None
        replies[path] = [answer.status_code, body]
    return replies


def published(engine: Engine, prefix: str) -> dict[str, Any]:
    """What the site and the reports read, without the new columns."""
    p = prefix
    return {
        "jobs": _rows(engine, f"SELECT {JOB_COLUMNS} FROM {p}jobs"),
        "refreshed": _rows(
            engine,
            f"SELECT COUNT(*) FROM {p}jobs WHERE scraped_at >= '{date.today() - timedelta(1)}'",
        ),
        "seen": _rows(engine, f"SELECT dedup_hash, job_id, times_seen FROM {p}seen_jobs"),
        "snapshots": _rows(
            engine,
            "SELECT role_category, top_skills, rising_skills, declining_skills, salary_p25,"
            " salary_p50, salary_p75, salary_sample_size, job_count, sponsorship_rate, top_cities"
            f" FROM {p}weekly_snapshots",
        ),
        "replies": _replies(),
    }


def _one_item_per_line(result: dict[str, Any]) -> str:
    sections = []
    for name, items in result.items():
        lines = (
            [f"{json.dumps(k)}: {json.dumps(v, ensure_ascii=False)}" for k, v in items.items()]
            if isinstance(items, dict)
            else [json.dumps(item, ensure_ascii=False) for item in items]
        )
        left, right = "{}" if isinstance(items, dict) else "[]"
        sections.append(f'"{name}": {left}\n' + ",\n".join(lines) + f"\n{right}")
    return "{\n" + ",\n".join(sections) + "\n}\n"


def main() -> None:
    import tempfile

    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        engine = create_engine(f"sqlite:///{folder}/before.db")
        with (
            patch.object(pg, "get_sync_engine", lambda: engine),
            patch.object(analysis, "get_sync_engine", lambda: engine),
        ):
            pg.init_database()
            collect(engine, "")
            analyse()
            result = published(engine, "")
    GOLDEN.write_text(_one_item_per_line(result))


if __name__ == "__main__":
    main()
