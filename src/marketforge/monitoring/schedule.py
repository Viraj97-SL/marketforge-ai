"""
When each job is due.

This table is the reference for "late" and "missing". It must match the cron
setting of the worker in Railway and `worker.py`.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, time, timedelta

MONDAY, TUESDAY, THURSDAY, SUNDAY = 0, 1, 3, 6
_LONGEST_GAP_DAYS = 31


@dataclass(frozen=True)
class JobSchedule:
    at: time
    grace: timedelta  # how long after the due time a missing run is reported
    weekdays: frozenset[int] = frozenset()
    month_day: int | None = None

    def _is_due_on(self, day: datetime) -> bool:
        return day.weekday() in self.weekdays or day.day == self.month_day

    def last_due(self, now: datetime) -> datetime:
        """The latest scheduled time that is not in the future."""
        today = datetime.combine(now.astimezone(UTC).date(), self.at, UTC)
        days = (today - timedelta(days=back) for back in range(_LONGEST_GAP_DAYS + 1))
        return next(day for day in days if day <= now and self._is_due_on(day))


# Railway only starts the worker for `ingest`. The other jobs wait for the next
# Tuesday or Thursday run, so their grace is longer than that wait.
SCHEDULE: Mapping[str, JobSchedule] = {
    "ingest": JobSchedule(time(7), timedelta(hours=3), frozenset({TUESDAY, THURSDAY})),
    "analysis": JobSchedule(time(7), timedelta(days=4), frozenset({MONDAY})),
    "retrain": JobSchedule(time(2), timedelta(days=5), frozenset({SUNDAY})),
    "external_stats": JobSchedule(time(3), timedelta(days=7), month_day=1),
    "research": JobSchedule(time(4), timedelta(days=5), frozenset({SUNDAY})),
}
_RUN_AFTER_INGEST = ("analysis", "retrain", "external_stats", "research")


def run_due_jobs(
    last_success: Mapping[str, datetime | None], now: datetime | None = None
) -> list[str]:
    """
    Which of analysis, retrain, external_stats and research should run now, in order.

    It starts nothing. The worker calls it after ingest, with
    `last_success_times()`, and runs the jobs it names.
    """
    moment = now or datetime.now(UTC)
    due = []
    for job in _RUN_AFTER_INGEST:
        last = last_success.get(job)
        if last is None or last < SCHEDULE[job].last_due(moment):
            due.append(job)
    return due


def last_success_times(now: datetime | None = None) -> dict[str, datetime | None]:
    """When each scheduled job last started a run that succeeded."""
    from marketforge.memory.postgres import get_sync_engine
    from marketforge.monitoring.readings import last_successes, read_runs

    return last_successes(read_runs(get_sync_engine(), now or datetime.now(UTC)))
