"""SPEC-006 FR-6, FR-7 and FR-12: a run is recorded, reported and never disturbed."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import pytest
import structlog

from marketforge.memory import postgres as pg
from marketforge.memory.postgres import PipelineRunStore
from marketforge.monitoring import monitored_run, report, telegram
from marketforge.monitoring.__main__ import main
from marketforge.utils.cost_tracker import active_cost_tracker
from tests.test_monitoring.conftest import NOW, Database

pytestmark = pytest.mark.usefixtures("plain_logging")

SECRET = "https://api.test/?key=AIzaLEAK"


def decoded(value: Any) -> Any:
    return json.loads(value) if isinstance(value, str) else value


def ingest_row(db: Database) -> dict[str, Any]:
    return next(r for r in db.rows("pipeline_runs") if r["dag_name"] == "worker_ingest")


def test_successful_ingest_sends_one_summary(db: Database, sent: list[str]) -> None:
    with monitored_run("ingest") as run:
        PipelineRunStore().start(run.run_id, "dag_ingest_primary")  # as run_data_collection does
        PipelineRunStore().finish(run.run_id, "running", jobs_scraped=2418, jobs_new=132)
        now = datetime.now(UTC).isoformat()
        report_ok = {"status": "ok", "reason": "", "count": 2418, "last_run": now}
        bad = {"status": "failed", "reason": "HTTP 500", "count": 0, "last_run": now}
        db.add_source_state({"reed": report_ok, "x": bad}, {})
        run.cost_tracker.record("a", "nlp", "gemini-3.5-flash-lite", 1_000_000, 0)
    assert len(sent) == 1
    first = sent[0].splitlines()[0]
    assert "ingest finished in under a minute" in first
    assert "2,418 jobs seen, 132 new. Sources: 1 ok, 1 with problems." in first
    assert "AI cost $0.30 in 1 calls" in first
    assert "Job source x failed: HTTP 500" in sent[0]
    row = ingest_row(db)
    assert (row["status"], row["jobs_scraped"]) == ("success", 2418)
    assert decoded(row["metadata"]) == {"llm_calls": 1}


def test_swallowed_exception_reaches_the_digest(db: Database, sent: list[str]) -> None:
    with monitored_run("retrain"):
        for _ in range(3):
            structlog.get_logger("t").warning("model.save_skipped", error=SECRET)
    assert "Logged 3x as warning: model.save_skipped" in sent[0]
    assert "AIzaLEAK" not in sent[0]


def test_crash_is_reported_recorded_and_raised_unchanged(db: Database, sent: list[str]) -> None:
    error = ValueError(SECRET)
    with pytest.raises(ValueError) as caught, monitored_run("ingest") as run:
        structlog.get_logger("t").error("just.before")
        raise error
    assert caught.value is error
    assert len(sent) == 1
    assert "ingest CRASHED" in sent[0] and "ValueError" in sent[0] and run.run_id in sent[0]
    assert "just.before" in sent[0]
    row = ingest_row(db)
    assert row["status"] == "failed"
    assert decoded(row["errors"]) == ["ValueError"]
    assert "AIzaLEAK" not in sent[0] + json.dumps([row, db.rows("alert_log")], default=str)


def test_every_crash_is_sent_and_then_recovery(db: Database, sent: list[str]) -> None:
    for _ in range(2):
        with pytest.raises(KeyError), monitored_run("ingest"):
            raise KeyError
    assert all("ingest CRASHED" in message for message in sent)
    assert len(sent) == 2
    with monitored_run("ingest"):
        pass
    assert "Recovered: The ingest job failed (KeyError)." in sent[2]


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit])
def test_an_interrupted_run_is_a_failure(
    db: Database, sent: list[str], stop: type[BaseException]
) -> None:
    with pytest.raises(stop), monitored_run("analysis"):
        raise stop
    assert db.rows("pipeline_runs", "status") == [{"status": "failed"}]


@pytest.mark.usefixtures("broken_db")
def test_database_down_does_not_stop_the_job(sent: list[str]) -> None:
    done = False
    with monitored_run("ingest"):
        done = True
    assert done
    assert "ingest finished" in sent[0]
    assert "database cannot be read (ConnectionError)" in sent[0]
    assert "could not be saved in pipeline_runs" in sent[0]
    assert "hunter2" not in sent[0]


@pytest.mark.usefixtures("broken_db")
def test_database_down_does_not_hide_a_crash(sent: list[str]) -> None:
    with pytest.raises(OSError), monitored_run("ingest"):
        raise OSError
    assert "ingest CRASHED" in sent[0]


def test_tables_created_by_the_job_itself(
    db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The first run ever starts before init_database()."""
    store = pg.PipelineRunStore
    with monkeypatch.context() as patch:
        patch.setattr(pg, "PipelineRunStore", None)
        context = monitored_run("ingest")
        context.__enter__()
    assert pg.PipelineRunStore is store
    context.__exit__(None, None, None)
    assert ingest_row(db)["status"] == "success"


def test_a_fault_in_the_report_is_told_too(
    db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*args: object) -> None:
        raise RuntimeError

    monkeypatch.setattr(report, "deliver", broken)
    with monitored_run("ingest"):
        pass
    with pytest.raises(KeyError), monitored_run("ingest"):
        raise KeyError
    assert "ingest finished, but its report could not be made" in sent[0]
    assert "ingest crashed, but its report could not be made" in sent[1]


def test_ai_calls_without_their_own_tracker_are_counted(db: Database, sent: list[str]) -> None:
    with monitored_run("analysis") as run:
        assert active_cost_tracker() is run.cost_tracker
    assert active_cost_tracker() is None


def test_long_runs_are_given_in_minutes(db: Database, sent: list[str]) -> None:
    with monitored_run("analysis") as run:
        run.started_at = datetime.now(UTC) - (NOW - NOW.replace(hour=7, minute=46))
    assert "finished in 14 min" in sent[0]


class TestCommands:
    def test_check_prints_and_sends(
        self, db: Database, sent: list[str], capsys: pytest.CaptureFixture[str]
    ) -> None:
        assert main(["check"]) == 0
        assert "late:retrain" in capsys.readouterr().out
        assert "retrain job is late" in sent[0]

    def test_check_fails_when_it_cannot_deliver(
        self, db: Database, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(telegram, "send_message", lambda message: False)
        assert main(["check"]) == 1

    def test_test_message(self, sent: list[str], monkeypatch: pytest.MonkeyPatch) -> None:
        assert main(["test-message"]) == 0
        assert "test message" in sent[0]
        monkeypatch.setattr(telegram, "send_message", lambda message: False)
        assert main(["test-message"]) == 1
