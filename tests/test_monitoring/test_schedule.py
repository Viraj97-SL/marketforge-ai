"""SPEC-006 FR-11: when each job is due, and which jobs the worker still owes."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from marketforge.monitoring.schedule import SCHEDULE, run_due_jobs


def at(day: int, hour: int = 8, month: int = 12) -> datetime:
    return datetime(2026, month, day, hour, tzinfo=UTC)


@pytest.mark.parametrize(
    ("job", "now", "due"),
    [
        ("ingest", at(24), at(24, 7)),  # Thursday
        ("ingest", at(24, 6), at(22, 7)),
        ("ingest", at(28), at(24, 7)),  # Monday looks back to Thursday
        ("analysis", at(22), at(21, 7)),
        ("retrain", at(22), at(20, 2)),
        ("external_stats", at(24), at(1, 3)),
        ("research", at(22), at(20, 4)),
        ("external_stats", at(1, 2), at(1, 3, month=11)),
    ],
)
def test_last_due_time(job: str, now: datetime, due: datetime) -> None:
    assert SCHEDULE[job].last_due(now) == due


def test_jobs_that_never_ran_are_due() -> None:
    assert run_due_jobs({}, at(22)) == ["analysis", "retrain", "external_stats", "research"]


def test_only_jobs_older_than_their_last_slot_are_due() -> None:
    last = {"analysis": at(17), "retrain": at(22), "external_stats": at(3), "research": at(22)}
    assert run_due_jobs(last, at(22)) == ["analysis"]


def test_nothing_is_due_on_thursday_after_a_good_tuesday() -> None:
    assert run_due_jobs(dict.fromkeys(SCHEDULE, at(22)), at(24)) == []


def test_ingest_is_never_listed_because_the_worker_has_just_run_it() -> None:
    assert "ingest" not in run_due_jobs({"ingest": None}, at(22))


def test_uses_the_current_time_by_default() -> None:
    assert run_due_jobs(dict.fromkeys(SCHEDULE, datetime.now(UTC))) == []
