"""SPEC-004 FR-17: a database is brought up to date at startup, or startup stops."""

from __future__ import annotations

import re
from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, inspect, text

from marketforge.memory import columns as columns_module
from marketforge.memory import postgres as pg
from marketforge.memory.columns import run_ddl
from marketforge.memory.migrations import (
    MigrationError,
    declared_columns,
    migrate,
    missing_columns,
    statements,
)
from marketforge.models.job import RawJob

Db = tuple[Engine, str]
NEW_JOB_COLUMNS = (
    "first_seen_at",
    "first_seen_basis",
    "salary_basis",
    "field_sources",
    "closed_on",
    "closed_reason",
    "merged_into",
    "split_from",
)
NEW_TABLES = ("job_sources", "job_weeks", "backfill_log")


def run(db: Db, *sql: str) -> None:
    with db[0].begin() as conn:
        for one in sql:
            conn.execute(text(one.format(p=db[1])))


def value(db: Db, sql: str) -> object:
    with db[0].connect() as conn:
        return conn.execute(text(sql.format(p=db[1]))).scalar()


def missing(db: Db) -> list[tuple[str, str]]:
    return missing_columns(db[0], declared_columns(statements(pg._DDL, db[0].dialect.name)))


@pytest.fixture
def fresh(db: Db) -> Iterator[Db]:
    """These tests change the schema, so the next one starts from a complete one."""
    yield db
    if db[1]:
        run(db, "DROP SCHEMA market CASCADE")


def job(job_id: str) -> RawJob:
    return RawJob(
        job_id=job_id, title="ML Engineer", company=job_id, location="London", url="", source="reed"
    )


def make_old(db: Db) -> None:
    """The database of the last release, with one job and one snapshot in it."""
    pg.JobStore().upsert_job(job("old"), "r1")
    run(
        db,
        *(f"ALTER TABLE {{p}}jobs DROP COLUMN {c}" for c in NEW_JOB_COLUMNS),
        *(f"DROP TABLE {{p}}{t}" for t in NEW_TABLES),
        "DELETE FROM {p}weekly_snapshots",
        "ALTER TABLE {p}weekly_snapshots DROP COLUMN method_version",
        "ALTER TABLE {p}weekly_snapshots DROP COLUMN source_coverage",
        "INSERT INTO {p}weekly_snapshots (week_start, job_count) VALUES ('2026-12-14', 9)",
    )


def test_the_last_release_is_upgraded_and_keeps_its_rows(fresh: Db) -> None:
    make_old(fresh)
    assert len(missing(fresh)) > len(NEW_JOB_COLUMNS)
    pg.init_database()
    pg.init_database()
    assert missing(fresh) == []
    assert value(fresh, "SELECT job_id FROM {p}jobs WHERE first_seen_at IS NULL") == "old"
    assert value(fresh, "SELECT method_version FROM {p}weekly_snapshots") == 1
    pg.JobStore().upsert_job(job("new"), "r2")


def test_a_very_old_table_gets_every_column_and_its_indexes(fresh: Db) -> None:
    """AC-19. Indexes name newer columns, so they can only be made after those columns."""
    run(
        fresh,
        "DROP TABLE {p}job_skills",
        "DROP TABLE {p}ml_features",
        "DROP TABLE {p}jobs",
        "CREATE TABLE {p}jobs (job_id TEXT PRIMARY KEY, dedup_hash TEXT NOT NULL,"
        " run_id TEXT NOT NULL, title TEXT NOT NULL, company TEXT NOT NULL, source TEXT NOT NULL)",
        "INSERT INTO {p}jobs VALUES ('old', 'h', 'r', 'ML Engineer', 'Acme', 'reed')",
    )
    pg.init_database()
    assert missing(fresh) == []
    schema = fresh[1].rstrip(".") or None
    indexes = {i["name"] for i in inspect(fresh[0]).get_indexes("jobs", schema=schema)}
    assert {"idx_jobs_posted", "idx_jobs_scraped"} <= indexes
    # The time of the migration is not when the old job was seen.
    assert value(fresh, "SELECT scraped_at FROM {p}jobs") is None
    assert value(fresh, "SELECT work_model FROM {p}jobs") == "unknown"
    if fresh[1]:
        run(
            fresh,
            "INSERT INTO {p}jobs (job_id, dedup_hash, run_id, title, company, source)"
            " VALUES ('new', 'h2', 'r', 'x', 'y', 'reed')",
        )
        assert value(fresh, "SELECT scraped_at FROM {p}jobs WHERE job_id = 'new'") is not None


def test_a_column_that_cannot_be_added_stops_startup_and_is_named(
    fresh: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    pg.JobStore().upsert_job(job("old"), "r1")
    broken = pg._DDL.replace(
        "found_by            TEXT,", "found_by TEXT, needed_a INT NOT NULL, needed_b INT NOT NULL,"
    )
    assert broken != pg._DDL
    monkeypatch.setattr(pg, "_DDL", broken)
    with pytest.raises(MigrationError, match=r"jobs\.needed_a .*jobs\.needed_b") as stopped:
        pg.init_database()
    assert "marketforge:marketforge" not in str(stopped.value)


def test_a_column_that_silently_did_not_appear_stops_startup(
    fresh: Db, monkeypatch: pytest.MonkeyPatch
) -> None:
    run(fresh, "ALTER TABLE {p}jobs DROP COLUMN salary_basis")
    monkeypatch.setattr("marketforge.memory.migrations.add_missing_column", lambda *args: None)
    with pytest.raises(MigrationError, match=r"jobs\.salary_basis"):
        pg.init_database()


def test_nothing_is_run_when_nothing_is_missing(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """So a normal start takes no lock on any table."""
    ran: list[str] = []
    monkeypatch.setattr(
        "marketforge.memory.migrations.run_ddl", lambda engine, sql: ran.append(sql)
    )
    pg.init_database()
    assert [sql for sql in ran if not sql.startswith("CREATE SCHEMA")] == []


def test_the_code_of_the_last_release_still_writes(fresh: Db) -> None:
    """It names none of the new columns. It runs during a release and after a rollback."""
    run(
        fresh,
        "DELETE FROM {p}weekly_snapshots",
        "INSERT INTO {p}jobs (job_id, dedup_hash, run_id, title, company, source, scraped_at)"
        " VALUES ('a', 'h', 'r', 't', 'c', 'reed', '2026-12-22T10:00:00')"
        " ON CONFLICT(job_id) DO UPDATE SET scraped_at = EXCLUDED.scraped_at",
        "INSERT INTO {p}weekly_snapshots (week_start, role_category) VALUES ('2026-12-21', 'all')",
    )
    assert value(fresh, "SELECT method_version FROM {p}weekly_snapshots") == 1


def test_new_columns_do_not_rewrite_or_check_old_rows() -> None:
    """PostgreSQL adds a column without a rewrite when it is empty or has a constant default."""
    declared = declared_columns(statements(pg._DDL, "postgresql"))
    assert {declared["jobs"][c] for c in NEW_JOB_COLUMNS} <= {
        "TEXT",
        "DATE",
        "JSONB",
        "TIMESTAMPTZ",
    }
    assert declared["weekly_snapshots"]["method_version"] == "INT NOT NULL DEFAULT 1"
    for table in NEW_TABLES:
        assert not any("REFERENCES" in d for d in declared[table].values())


def test_jobs_are_never_silently_skipped_on_conflict() -> None:
    """NFR-4."""
    import inspect as source
    from pathlib import Path

    from marketforge.memory import backfill, job_records

    for module in (pg.JobStore.upsert_job, job_records, backfill):
        words = source.getsource(module)
        assert not re.search(r"INTO \{self\._jobs(?:_t)?\}.*?DO NOTHING", words, re.S)
    found = [
        p for p in Path("src").rglob("*.py") if "INTO market.jobs" in p.read_text(encoding="utf-8")
    ]
    assert found == []


@pytest.mark.parametrize("free_after", [2, None])
def test_a_busy_table_is_tried_again_and_then_reported(
    fresh: Db, monkeypatch: pytest.MonkeyPatch, free_after: int | None
) -> None:
    engine, prefix = fresh
    if not prefix:
        pytest.skip("only PostgreSQL waits for table locks")
    monkeypatch.setattr(columns_module, "LOCK_WAIT", "50ms")
    monkeypatch.setattr(columns_module, "LOCK_ATTEMPTS", 4)
    reader = engine.connect()
    reader.execute(text("SELECT 1 FROM market.jobs"))
    pauses: list[float] = []

    def pause(seconds: float) -> None:
        pauses.append(seconds)
        if len(pauses) == free_after:
            reader.rollback()

    monkeypatch.setattr(columns_module.time, "sleep", pause)
    statement = "ALTER TABLE market.jobs ADD COLUMN extra TEXT"
    if free_after:
        run_ddl(engine, statement)
        assert len(pauses) == free_after
    else:
        with pytest.raises(Exception, match="lock timeout"):
            run_ddl(engine, statement)
        reader.rollback()
    reader.close()


def test_two_processes_can_start_together(fresh: Db) -> None:
    from concurrent.futures import ThreadPoolExecutor

    engine, prefix = fresh
    if not prefix:
        pytest.skip("SQLite is used by one process")
    make_old(fresh)
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda _: migrate(engine, pg._DDL), range(3)))
    assert missing(fresh) == []


def test_method_2_is_announced_as_not_ready(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    from structlog.testing import capture_logs

    from marketforge.config.settings import PipelineSettings, settings

    assert PipelineSettings(_env_file=None).postings_method == 1
    monkeypatch.setenv("POSTINGS_METHOD", "2")
    monkeypatch.setattr(settings, "pipeline", PipelineSettings(_env_file=None))
    import structlog

    monkeypatch.setattr(pg, "logger", structlog.get_logger("fresh"))
    with capture_logs() as logs:
        pg.init_database()
    assert "postings.method_not_available" in {entry["event"] for entry in logs}
