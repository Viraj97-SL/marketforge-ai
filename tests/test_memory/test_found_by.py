"""SPEC-003 FR-17: how each job was found, on new and existing databases."""

from __future__ import annotations

import pytest
from pydantic import ValidationError
from sqlalchemy import Engine, inspect, text

from marketforge.connectors.career_page import parse_career_page
from marketforge.memory import postgres as pg
from marketforge.memory.columns import add_missing_column
from marketforge.models.job import RawJob

Db = tuple[Engine, str]


def job(job_id: str = "a", found_by: str | None = "feed") -> RawJob:
    return RawJob.model_validate(
        {
            "job_id": job_id,
            "title": "ML Engineer",
            "company": job_id,
            "location": "London",
            "url": "https://x.test/1",
            "source": "ats_direct",
            "found_by": found_by,
        }
    )


def found_by(db: Db) -> dict[str, str | None]:
    engine, prefix = db
    with engine.connect() as conn:
        found = conn.execute(text(f"SELECT job_id, found_by FROM {prefix}jobs")).fetchall()
    return {row[0]: row[1] for row in found}


def columns(db: Db) -> list[str]:
    engine, prefix = db
    schema = prefix.rstrip(".") or None
    return [c["name"] for c in inspect(engine).get_columns("jobs", schema=schema)]


def test_existing_database_gets_the_column_and_keeps_its_jobs(db: Db) -> None:
    engine, prefix = db
    pg.JobStore().upsert_job(job("old"), "r1")
    with engine.begin() as conn:
        conn.execute(text(f"ALTER TABLE {prefix}jobs DROP COLUMN found_by"))
    assert "found_by" not in columns(db)

    pg.init_database()
    pg.init_database()  # and again, as every start does

    assert columns(db).count("found_by") == 1
    pg.JobStore().upsert_job(job("new"), "r2")
    assert found_by(db) == {"old": None, "new": "feed"}


def test_value_is_kept_on_refresh_and_filled_in_when_missing(db: Db) -> None:
    store = pg.JobStore()
    store.upsert_job(job("a", "page_data"), "r1")
    store.upsert_job(job("b", None), "r1")
    store.refresh_seen(["a", "b"], [job("a").dedup_hash])
    assert found_by(db) == {"a": "page_data", "b": None}
    store.upsert_job(job("a", None), "r2")
    store.upsert_job(job("b", "feed"), "r2")
    assert found_by(db) == {"a": "page_data", "b": "feed"}


def test_a_failed_migration_is_not_hidden(db: Db) -> None:
    engine, _ = db
    with pytest.raises(Exception, match="no_such_table"):
        add_missing_column(engine, "no_such_table", "found_by", "TEXT")


def test_only_known_values_are_accepted() -> None:
    with pytest.raises(ValidationError):
        job(found_by="guess")


def test_careers_pages_are_page_data() -> None:
    markup = '<li><a href="/j/1">Data Scientist</a> London</li>'
    [found], _ = parse_career_page(
        markup, "https://acme.test/careers", company="Acme", source="career_pages", id_prefix="cp"
    )
    assert found.found_by == "page_data"
