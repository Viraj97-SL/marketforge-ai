"""
What happened to each job source, and what to do about it next run.

A source used to report only a job count, so a blocked site, a wrong URL and a
quiet week all looked like zero, and three zeros disabled the source for good.
Here each source ends a run with one outcome and a reason. Repeated zeros pause
it for a few days, after which it is tried again.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta
from statistics import median
from typing import Any, Literal, NamedTuple

import httpx
import structlog

from marketforge.connectors.page_fetcher import ROBOTS_REASONS, PageFetchError

logger = structlog.get_logger(__name__)

Status = Literal["ok", "empty", "partial", "blocked", "failed", "off", "needs_browser"]
FetchResult = Literal["ok", "blocked", "failed", "crashed", "needs_browser"]

ZERO_RUNS_BEFORE_PAUSE = 3
RETRY_AFTER = timedelta(days=6)  # under a week, so a weekly slot is not missed
HISTORY_LENGTH = 4
MIN_HISTORY_FOR_ALERT = 3
MIN_TYPICAL_YIELD = 10  # small sources swing too much to alert on
SHARP_DROP_RATIO = 0.5
_BLOCKED_CODES = frozenset({401, 403, 407, 429, 451})
_MAX_REASONS = 8


class Fetch(NamedTuple):
    result: FetchResult
    detail: str = ""


class Outcome(NamedTuple):
    status: Status
    reason: str = ""


_fetches: ContextVar[list[Fetch] | None] = ContextVar("source_fetches", default=None)


@contextmanager
def collect_fetches() -> Iterator[list[Fetch]]:
    """Gather every record_*() call made by one source, including its subtasks."""
    log: list[Fetch] = []
    token = _fetches.set(log)
    try:
        yield log
    finally:
        _fetches.reset(token)


def _record(fetch: Fetch) -> None:
    log = _fetches.get()
    if log is not None:
        log.append(fetch)


def is_blocked(code: int) -> bool:
    """True when the site refuses us or asks us to slow down."""
    return code in _BLOCKED_CODES


def record_status(code: int, label: str) -> None:
    """Record an HTTP response. `label` must not contain keys or full URLs."""
    if code < 400:
        _record(Fetch("ok"))
    else:
        _record(Fetch("blocked" if is_blocked(code) else "failed", f"{label} HTTP {code}"))


def record_blocked(detail: str) -> None:
    _record(Fetch("blocked", detail))


def record_problem(detail: str) -> None:
    """Record an answer that arrived but is incomplete or proves nothing."""
    _record(Fetch("failed", detail))


def record_needs_browser(label: str) -> None:
    """Record a page whose jobs are loaded by JavaScript, so that we cannot see them."""
    _record(Fetch("needs_browser", f"{label} needs_browser"))


def record_error(exc: Exception, label: str) -> None:
    """Record an exception by type only: its text can hold a URL with an API key."""
    if isinstance(exc, httpx.HTTPStatusError):
        code = exc.response.status_code
        if code < 400:  # a redirect we did not follow: the feed has moved
            _record(Fetch("failed", f"{label} HTTP {code}"))
        else:
            record_status(code, label)
    elif isinstance(exc, PageFetchError):
        refused = exc.reason in ROBOTS_REASONS
        _record(Fetch("blocked" if refused else "failed", f"{label} {exc.reason}"))
    else:
        _record(Fetch("failed", f"{label} {type(exc).__name__}"))


def record_crash(exc: Exception) -> None:
    """Record that the agent itself stopped, whatever its requests returned."""
    _record(Fetch("crashed", f"agent stopped: {type(exc).__name__}"))


def record_missing_key(name: str) -> None:
    _record(Fetch("failed", f"{name} is not set"))


def classify(job_count: int, fetches: list[Fetch]) -> Outcome:
    """Reduce a source's fetches to one outcome."""
    if not fetches and not job_count:
        return Outcome("failed", "made no requests")
    bad = [f for f in fetches if f.result != "ok"]
    details = list(dict.fromkeys(f.detail for f in bad))
    reason = "; ".join(details[:_MAX_REASONS])
    if len(details) > _MAX_REASONS:
        reason += f"; and {len(details) - _MAX_REASONS} more"
    if not bad:
        return Outcome("ok" if job_count else "empty")
    if any(f.result == "crashed" for f in bad):
        return Outcome("failed", reason)
    if job_count or len(bad) < len(fetches):
        return Outcome("partial", reason)
    if all(f.result == "needs_browser" for f in bad):
        return Outcome("needs_browser", reason)
    return Outcome("blocked" if any(f.result == "blocked" for f in bad) else "failed", reason)


def switched_off_sources() -> frozenset[str]:
    from marketforge.config.settings import settings

    enabled = {
        "adzuna": settings.sources.adzuna_enabled,
        "ai_scraper": settings.sources.ai_scraper_enabled,
    }
    return frozenset(source for source, on in enabled.items() if not on)


def _now(now: datetime | None) -> datetime:
    return now or datetime.now(UTC)


def plan_sources(
    sources: list[str],
    adaptive: Mapping[str, Any],
    switched_off: frozenset[str] = frozenset(),
    now: datetime | None = None,
) -> tuple[list[str], dict[str, Outcome]]:
    """
    Split sources into those to run and those to skip, with the reason.

    The old `disabled_sources` list is ignored on purpose: many entries were
    there because of our own wrong URLs, so each gets a fresh start.
    """
    health = adaptive.get("source_health", {})
    active: list[str] = []
    skipped: dict[str, Outcome] = {}
    for source in sources:
        retry_after = health.get(source, {}).get("retry_after")
        if source in switched_off:
            skipped[source] = Outcome("off", "switched off in settings")
        elif retry_after and _now(now) < datetime.fromisoformat(retry_after):
            skipped[source] = Outcome("empty", f"paused until {retry_after[:10]}")
        else:
            active.append(source)
    return active, skipped


def _updated_health(
    previous: Mapping[str, Any], count: int, outcome: Outcome, now: datetime
) -> dict[str, Any]:
    zero_runs = 0 if count else previous.get("zero_runs", 0) + 1
    pause = zero_runs >= ZERO_RUNS_BEFORE_PAUSE
    return {
        "status": outcome.status,
        "reason": outcome.reason,
        "count": count,
        "zero_runs": zero_runs,
        "last_run": now.isoformat(),
        "retry_after": (now + RETRY_AFTER).isoformat() if pause else None,
    }


def sharp_drops(counts: Mapping[str, int], history: Mapping[str, list[int]]) -> list[str]:
    """One message per source whose count fell well below its usual level."""
    messages = []
    for source, count in counts.items():
        past = history.get(source, [])
        if len(past) < MIN_HISTORY_FOR_ALERT:
            continue
        typical = median(past)
        if typical >= MIN_TYPICAL_YIELD and count < typical * SHARP_DROP_RATIO:
            messages.append(
                f"{source} returned {count} jobs; it usually returns about {typical:.0f}"
            )
    return messages


def update_adaptive(
    adaptive: Mapping[str, Any],
    counts: Mapping[str, int],
    outcomes: Mapping[str, Outcome],
    now: datetime | None = None,
) -> tuple[dict[str, Any], list[str]]:
    """Next run's adaptive params, plus alert messages. The input is not changed."""
    moment = _now(now)
    history: dict[str, list[int]] = adaptive.get("source_yields", {})
    health: dict[str, Any] = adaptive.get("source_health", {})
    alerts = sharp_drops(counts, history)
    new_history = {
        **history,
        **{s: [*history.get(s, []), n][-HISTORY_LENGTH:] for s, n in counts.items()},
    }
    new_health = {
        **health,
        **{
            s: _updated_health(
                health.get(s, {}), n, outcomes.get(s, Outcome("ok" if n else "empty")), moment
            )
            for s, n in counts.items()
        },
    }
    kept = {k: v for k, v in adaptive.items() if k != "disabled_sources"}
    return {**kept, "source_yields": new_history, "source_health": new_health}, alerts


def write_alerts(messages: list[str], department: str = "data_collection") -> int:
    """Store alerts in market.alert_log as warnings. Never sends email."""
    from sqlalchemy import text

    from marketforge.memory.postgres import get_sync_engine

    if not messages:
        return 0
    try:
        engine = get_sync_engine()
        table = "alert_log" if engine.dialect.name == "sqlite" else "market.alert_log"
        with engine.begin() as conn:
            for message in messages:
                conn.execute(
                    text(
                        f"INSERT INTO {table} (alert_id, severity, department, message, dispatched_at)"
                        " VALUES (:id, 2, :dept, :msg, :now)"
                    ),
                    {
                        "id": uuid.uuid4().hex,
                        "dept": department,
                        "msg": message[:500],
                        "now": _now(None).isoformat(),
                    },
                )
    except Exception as exc:  # an alert must never stop collection
        logger.error("source_health.alert_write_failed", error=type(exc).__name__)
        return 0
    logger.warning("source_health.alerts", messages=messages)
    return len(messages)
