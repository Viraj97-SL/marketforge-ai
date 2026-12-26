"""An initialised database on SQLite and PostgreSQL, and a Telegram that only records."""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator
from datetime import UTC, datetime, timedelta
from itertools import count
from pathlib import Path
from typing import Any

import pytest
import structlog
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from marketforge.memory import postgres as pg
from marketforge.monitoring import telegram

NOW = datetime(2026, 12, 24, 8, tzinfo=UTC)  # a Thursday, one hour after ingest starts
TOKEN = "123456789:TEST-not-a-real-token"
TABLES = (
    "job_skills",
    "jobs",
    "pipeline_runs",
    "agent_state",
    "alert_log",
    "weekly_snapshots",
    "external_ons_vacancies",
    "external_sponsor_matches",
    "external_ashe_salary",
    "external_grad_employment",
    "external_grad_headcount",
)


def _postgres_url() -> str:
    url = os.environ.get("TEST_POSTGRES_URL", "")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    target = make_url(url)
    local = target.host in ("localhost", "127.0.0.1")
    if not local or not (target.database or "").endswith("_test"):
        pytest.fail("TEST_POSTGRES_URL must be a local database whose name ends in _test")
    return url


class Database:
    """Fills tables with the rows a healthy or broken week would leave."""

    def __init__(self, engine: Engine, prefix: str) -> None:
        self.engine, self.prefix = engine, prefix
        self.ids = count(1)

    def insert(self, table: str, **values: Any) -> None:
        names, marks = ", ".join(values), ", ".join(f":{name}" for name in values)
        plain = {k: v.isoformat() if isinstance(v, datetime) else v for k, v in values.items()}
        self.run(f"INSERT INTO {self.prefix}{table} ({names}) VALUES ({marks})", **plain)

    def run(self, sql: str, **params: Any) -> None:
        with self.engine.begin() as conn:
            conn.execute(text(sql), params)

    def rows(self, table: str, columns: str = "*") -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            result = conn.execute(text(f"SELECT {columns} FROM {self.prefix}{table}"))
            return [dict(row) for row in result.mappings()]

    def drop(self, table: str) -> None:
        self.run(
            f"DROP TABLE {self.prefix}{table} CASCADE" if self.prefix else f"DROP TABLE {table}"
        )

    def add_run(self, job: str, started: datetime, status: str = "success", **values: Any) -> str:
        run_id = f"{job}-{started:%Y%m%d%H%M}"
        self.insert(
            "pipeline_runs",
            run_id=run_id,
            dag_name=f"worker_{job}",
            started_at=started,
            status=status,
            **values,
        )
        return run_id

    def add_source_state(self, health: dict[str, Any], yields: dict[str, list[int]]) -> None:
        params = json.dumps({"source_health": health, "source_yields": yields})
        self.insert(
            "agent_state",
            agent_id="data_collection_lead_v1",
            department="data_collection",
            adaptive_params=params,
        )

    def add_jobs(self, number_of_jobs: int, *, with_skills: bool, prefix: str = "j") -> None:
        for number in range(number_of_jobs):
            job_id = f"{prefix}{number}"
            self.insert(
                "jobs",
                job_id=job_id,
                dedup_hash=job_id,
                run_id="r",
                title="ML Engineer",
                company="Acme",
                source="reed",
                description="d" * 200,
                scraped_at=NOW - timedelta(hours=1),
            )
            if with_skills:
                self.insert(
                    "job_skills",
                    id=next(self.ids),
                    job_id=job_id,
                    skill="Python",
                    extraction_method="gate1",
                )

    def fill_healthy(self) -> None:
        hour = timedelta(hours=1)
        self.add_run("ingest", NOW - hour, llm_cost_usd=0.4, metadata='{"llm_calls": 5}')
        self.add_run("analysis", NOW - 2 * 24 * hour)
        self.add_run("retrain", NOW - 2 * 24 * hour)
        self.add_run("external_stats", NOW - 20 * 24 * hour)
        self.add_run("research", NOW - 2 * 24 * hour)
        good = {"status": "ok", "reason": "", "count": 50, "zero_runs": 0, "retry_after": None}
        self.add_source_state(
            {"reed": {**good, "last_run": (NOW - hour / 2).isoformat()}}, {"reed": [50, 51, 49, 50]}
        )
        self.add_jobs(20, with_skills=True)
        for weeks, jobs in ((0, 100), (1, 110), (2, 105)):
            self.insert(
                "weekly_snapshots",
                snapshot_id=weeks + 1,
                week_start=f"{datetime(2026, 12, 21) - timedelta(weeks=weeks):%Y-%m-%d}",
                job_count=jobs,
                computed_at=NOW - timedelta(weeks=weeks),
            )
        self._fill_external(NOW - 20 * 24 * hour)

    def _fill_external(self, fetched: datetime) -> None:
        month = {"month": "2026-10", "industry_code": "c", "industry_label": "l"}
        self.insert(
            "external_ons_vacancies", id=1, vacancies_index=1.0, fetched_at=fetched, **month
        )
        self.insert("external_sponsor_matches", company_name_normalized="a", fetched_at=fetched)
        soc = {"role_category": "all", "soc_code": "2134", "soc_title": "t", "year": 2026}
        self.insert("external_ashe_salary", id=1, fetched_at=fetched, **soc)
        rates = dict.fromkeys(
            ("employment_rate", "hs_employment_rate", "unemployment_rate", "inactivity_rate"), 1.0
        )
        self.insert("external_grad_employment", year=2025, fetched_at=fetched, **rates)
        self.insert(
            "external_grad_headcount",
            year="2025",
            subject="c",
            qualifiers_count=1,
            fetched_at=fetched,
        )


@pytest.fixture(params=["sqlite", "postgresql"])
def db(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Database]:
    sqlite = request.param == "sqlite"
    engine = create_engine(f"sqlite:///{tmp_path / 'monitor.db'}" if sqlite else _postgres_url())
    prefix = "" if sqlite else "market."
    monkeypatch.setattr(pg, "get_sync_engine", lambda: engine)
    pg.init_database()
    database = Database(engine, prefix)
    for table in TABLES:
        database.run(f"DELETE FROM {prefix}{table}")
    yield database
    engine.dispose()


@pytest.fixture
def broken_db(monkeypatch: pytest.MonkeyPatch) -> None:
    """A database that refuses connections, with a password in the error."""

    def refuse() -> Engine:
        raise ConnectionError("cannot reach postgresql://user:hunter2@db:5432/x")

    monkeypatch.setattr(pg, "get_sync_engine", refuse)


@pytest.fixture
def configured(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    from marketforge.config.settings import settings

    monkeypatch.setattr(settings.monitoring, "telegram_bot_token", SecretStr(TOKEN))
    monkeypatch.setattr(settings.monitoring, "telegram_chat_id", "42")


@pytest.fixture
def sent(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Messages that would have been sent."""
    messages: list[str] = []

    def record(message: str) -> bool:
        messages.append(message)
        return True

    monkeypatch.setattr(telegram, "send_message", record)
    return messages


@pytest.fixture
def plain_logging(monkeypatch: pytest.MonkeyPatch) -> Iterator[Callable[[], None]]:
    """The real processors, but no cached loggers that would outlive the test."""
    from marketforge.utils import logger as log_module

    before = structlog.get_config()
    configure = structlog.configure

    def uncached(**options: Any) -> None:
        configure(**{**options, "cache_logger_on_first_use": False})

    monkeypatch.setattr(log_module.structlog, "configure", uncached)
    log_module.setup_logging()
    yield log_module.setup_logging
    configure(**before)
