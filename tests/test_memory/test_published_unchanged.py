"""SPEC-004 G3, rollout step 1: this release records more and publishes the same."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine, text

from marketforge.agents.market_analysis import lead_agent as analysis
from marketforge.memory import backfill
from marketforge.nlp.pay import MAX_PAY, MIN_PAY
from tests.test_memory import published_scenario as scenario

Db = tuple[Engine, str]


@pytest.fixture
def week(db: Db, monkeypatch: pytest.MonkeyPatch) -> Db:
    """The scenario of published_scenario.py, collected into an empty database."""
    engine, prefix = db
    monkeypatch.setattr(analysis, "get_sync_engine", lambda: engine)
    with engine.begin() as conn:
        for table in (*scenario.TABLES, "job_sources", "job_weeks", "backfill_log"):
            conn.execute(text(f"DELETE FROM {prefix}{table}"))
    scenario.collect(engine, prefix)
    return db


def _published_before() -> dict[str, Any]:
    """
    The recording, with the one change that the owner approved on 2026-12-26:
    the job list no longer shows pay that cannot be yearly, such as a day rate.
    """
    before: dict[str, Any] = json.loads(scenario.GOLDEN.read_text(encoding="utf-8"))
    _, body = before["replies"]["jobs?page_size=100"]
    hidden = 0
    for job in body["jobs"]:
        stated = [job[end] for end in ("salary_min", "salary_max") if job[end] is not None]
        if any(not MIN_PAY <= amount <= MAX_PAY for amount in stated):
            job["salary_min"] = job["salary_max"] = None
            hidden += 1
    assert hidden > 0
    body["jobs"].sort(key=json.dumps)  # in the order that the scenario compares
    return before


def _published_now(week: Db) -> dict[str, Any]:
    """Without `status` and `closed_on`, which the job list has since 2026-12-26 (FR-16)."""
    now = scenario.published(*week)
    _, body = now["replies"]["jobs?page_size=100"]
    body["jobs"] = [
        {name: value for name, value in job.items() if name not in ("status", "closed_on")}
        for job in body["jobs"]
    ]
    body["jobs"].sort(key=json.dumps)
    return now


def test_everything_published_is_the_same_as_before(week: Db) -> None:
    before = _published_before()
    scenario.analyse()
    assert _published_now(week) == before


def test_the_backfill_and_its_undo_publish_the_same_too(week: Db) -> None:
    engine, prefix = week
    with engine.begin() as conn:  # as if the last release had stored everything
        for table in ("job_sources", "job_weeks"):
            conn.execute(text(f"DELETE FROM {prefix}{table}"))
        conn.execute(
            text(
                f"UPDATE {prefix}jobs SET first_seen_at = NULL, first_seen_basis = NULL,"
                " salary_basis = NULL"
            )
        )
    before = _published_before()
    assert backfill.run(engine, "b").changes["jobs: filled in"] == len(before["jobs"])
    scenario.analyse()
    assert _published_now(week) == before
    undone, kept = backfill.Writer(engine).undo("b")
    assert (undone > 0, kept) == (True, 0)
    scenario.analyse()
    assert _published_now(week) == before


def test_the_new_records_do_see_the_difference(week: Db) -> None:
    """The scenario would prove nothing if the two methods agreed on it."""
    engine, prefix = week
    with engine.connect() as conn:
        stored, in_sources = (
            {
                row[0]: row[1]
                for row in conn.execute(
                    text(
                        f"SELECT salary_basis, COUNT(*) FROM {prefix}{table} GROUP BY salary_basis"
                    )
                )
            }
            for table in ("jobs", "job_sources")
        )
    assert min(stored[basis] for basis in ("source_field", "advert_text", "unverified")) > 0
    # Pay that the source guessed is only in the source's own record.
    assert in_sources["estimated"] > 0
    assert "estimated" not in stored
