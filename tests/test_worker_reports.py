"""worker.py reports each job and catches up on the ones Railway never starts (SPEC-006)."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from types import SimpleNamespace

import pytest

import worker
from marketforge import monitoring


@pytest.fixture
def ran(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Replaces every job, and notes which ran and which were reported."""
    calls: list[str] = []

    @contextmanager
    def reported(name: str) -> Iterator[SimpleNamespace]:
        calls.append(f"report {name}")
        yield SimpleNamespace(run_id="run-1")

    monkeypatch.setattr(monitoring, "monitored_run", reported)
    monkeypatch.setattr(monitoring, "last_success_times", dict)
    monkeypatch.setattr(monitoring, "run_due_jobs", lambda _: ["analysis", "retrain"])
    monkeypatch.setattr(worker, "job_ingest", lambda run: calls.append(f"ingest {run.run_id}"))
    monkeypatch.setattr(worker, "job_cache_refresh", lambda: calls.append("cache"))
    for name in ("analysis", "retrain"):
        monkeypatch.setitem(worker.JOBS, name, lambda name=name: calls.append(name))
    return calls


def test_overdue_jobs_follow_ingest(ran: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("sys.argv", ["worker.py", "--run-now", "ingest"])
    worker.main()
    assert ran == [
        "report ingest",
        "ingest run-1",
        "report analysis",
        "analysis",
        "report retrain",
        "retrain",
    ]


def test_a_failed_follow_up_does_not_stop_the_next(
    ran: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken() -> None:
        raise RuntimeError

    monkeypatch.setitem(worker.JOBS, "analysis", broken)
    worker.run_ingest_and_due_jobs()
    assert ran[-1] == "retrain"


def test_a_failed_ingest_still_fails_the_worker(
    ran: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(run: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(worker, "job_ingest", broken)
    with pytest.raises(RuntimeError):
        worker.run_ingest_and_due_jobs()
    assert ran == ["report ingest"]


def test_clearing_the_cache_is_not_reported(ran: list[str]) -> None:
    worker.run_job("cache")
    assert ran == ["cache"]
