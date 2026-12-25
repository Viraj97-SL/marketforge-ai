"""Run a job, record it, and tell the owner how it went."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import structlog

from marketforge.memory import postgres
from marketforge.monitoring import telegram
from marketforge.monitoring.assess import assess
from marketforge.monitoring.capture import LogEvent, capture_logs
from marketforge.monitoring.checks import check_log_events, latest_reports
from marketforge.monitoring.delivery import app_name, deliver
from marketforge.monitoring.findings import CRITICAL, WARNING, Assessment, Finding
from marketforge.monitoring.readings import read_runs, read_sources
from marketforge.utils.cost_tracker import CostTracker, use_cost_tracker
from marketforge.utils.logger import setup_logging

logger = structlog.get_logger(__name__)


@dataclass
class MonitoredRun:
    """
    One run of a job.

    Use `run_id` for everything the job writes, and `cost_tracker` for its AI
    calls. Do not start or finish the row in pipeline_runs: this does.
    """

    job: str
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    run_id: str = ""
    recorded: bool = False

    def __post_init__(self) -> None:
        self.run_id = self.run_id or f"worker_{self.job}_{uuid.uuid4().hex[:8]}"
        self.cost_tracker = CostTracker(run_id=self.run_id)

    def start(self) -> None:
        postgres.PipelineRunStore().start(self.run_id, f"worker_{self.job}")
        self.recorded = True

    def finish(self, status: str, **values: Any) -> None:
        if not self.recorded:  # the tables may not have existed when the job started
            self.start()
        calls = int(self.cost_tracker.summary["calls"])
        cost = round(self.cost_tracker.total_usd, 6)
        postgres.PipelineRunStore().finish(
            self.run_id, status, llm_cost_usd=cost, metadata={"llm_calls": calls}, **values
        )

    @property
    def minutes(self) -> str:
        minutes = (datetime.now(UTC) - self.started_at).total_seconds() / 60
        return f"{minutes:.0f} min" if minutes >= 1 else "under a minute"


def _attempt(step: str, action: Callable[..., None], *args: Any, **values: Any) -> bool:
    """Monitoring must never stop a job, so nothing raised here gets out."""
    try:
        action(*args, **values)
    except Exception as exc:
        logger.error("monitoring.step_failed", step=step, error=type(exc).__name__)
        return False
    return True


def _collection_summary(run: MonitoredRun) -> str:
    engine = postgres.get_sync_engine()
    row = next(r for r in read_runs(engine, run.started_at) if r.run_id == run.run_id)
    reports = latest_reports(read_sources(engine)).values()
    mine = [r for r in reports if r.last_run >= run.started_at]
    good = sum(r.status in ("ok", "empty") for r in mine)
    return (
        f" {row.jobs_seen:,} jobs seen, {row.jobs_new:,} new."
        f" Sources: {good} ok, {len(mine) - good} with problems."
    )


def _headline(run: MonitoredRun) -> str:
    text = f"\N{WHITE HEAVY CHECK MARK} {app_name()}: {run.job} finished in {run.minutes}."
    if run.job == "ingest":
        try:
            text += _collection_summary(run)
        except Exception as exc:
            logger.error("monitoring.summary_failed", error=type(exc).__name__)
            text += " Job numbers could not be read."
    calls = run.cost_tracker.summary["calls"]
    return f"{text} AI cost ${run.cost_tracker.total_usd:.2f} in {calls} calls."


def _report_success(run: MonitoredRun, events: Sequence[LogEvent]) -> None:
    saved = _attempt("finish", run.finish, "success")
    now = datetime.now(UTC)
    assessment = assess(now)
    findings = [*assessment.findings, *check_log_events(events)]
    if not saved:
        text = (
            f"The result of this {run.job} run could not be saved in pipeline_runs, so it may "
            "be reported as late or stuck. Check the database."
        )
        findings.append(Finding(f"run_record:{run.job}", WARNING, text, recovers=False))
    deliver(Assessment(tuple(findings), assessment.judged), now, _headline(run))


def _report_crash(run: MonitoredRun, events: Sequence[LogEvent], error: str) -> None:
    _attempt("finish", run.finish, "failed", errors=[error])
    # The same key as the check, so the next good run sends "recovered".
    text = f"The {run.job} job failed ({error}). Its old results stay in use until it succeeds."
    crash = Finding(f"failed:{run.job}", CRITICAL, text)
    findings = (crash, *check_log_events(events))
    now = datetime.now(UTC)
    heading = (
        f"\N{POLICE CARS REVOLVING LIGHT} {app_name()}: {run.job} CRASHED after {run.minutes} with "
        f"{error}. Open the worker's logs in Railway and search for {run.run_id}."
    )
    deliver(Assessment(findings, frozenset()), now, heading)


def _last_resort(run: MonitoredRun, outcome: str) -> None:
    telegram.send_message(
        f"{app_name()}: {run.job} {outcome}, but its report could not be made. "
        f"Open the worker's logs in Railway and search for {run.run_id}."
    )


@contextmanager
def monitored_run(job_name: str) -> Iterator[MonitoredRun]:
    """
    Record a job in pipeline_runs and send its result to Telegram.

    A crash is reported at once and raised again unchanged. Its text can hold
    secrets, so only the type is stored and sent.
    """
    _attempt("logging", setup_logging)
    run = MonitoredRun(job_name)
    _attempt("start", run.start)
    with capture_logs() as log, use_cost_tracker(run.cost_tracker):
        try:
            yield run
        except BaseException as exc:
            if not _attempt("report", _report_crash, run, log.events, type(exc).__name__):
                _last_resort(run, "crashed")
            raise
    if not _attempt("report", _report_success, run, log.events):
        _last_resort(run, "finished")
