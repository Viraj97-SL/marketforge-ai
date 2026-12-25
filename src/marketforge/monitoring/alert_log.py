"""
Which findings the owner already knows, kept in market.alert_log.

A sent finding is a row of department "monitoring". `alert_id` is the finding's
key, "#" and a random part; `acknowledged_at` is set when the finding clears.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from marketforge.monitoring.findings import INFO, Finding
from marketforge.monitoring.readings import parse_time, table

DEPARTMENT = "monitoring"
REPEAT_AFTER = timedelta(hours=24)
_MEMORY = timedelta(days=30)


@dataclass(frozen=True)
class SentAlert:
    key: str
    message: str
    sent_at: datetime
    is_open: bool


def _insert(conn: Connection, target: str, finding: Finding, now: datetime) -> None:
    conn.execute(
        text(
            f"INSERT INTO {target}"
            " (alert_id, severity, department, message, dispatched_at, acknowledged_at)"
            " VALUES (:id, :severity, :department, :message, :now, :closed)"
        ),
        {
            "id": f"{finding.key}#{uuid.uuid4().hex}",
            "severity": finding.severity,
            "department": DEPARTMENT,
            "message": finding.message[:500],
            "now": now.isoformat(),
            "closed": None if finding.recovers else now.isoformat(),
        },
    )


def read_sent(engine: Engine, now: datetime) -> list[SentAlert]:
    """Alerts of the last month, and older ones that never cleared. Newest first."""
    with engine.connect() as conn:
        rows = conn.execute(
            text(
                "SELECT alert_id, message, dispatched_at, acknowledged_at"
                f" FROM {table(engine, 'alert_log')} WHERE department = :department"
                " AND (acknowledged_at IS NULL OR dispatched_at >= :since)"
                " ORDER BY dispatched_at DESC"
            ),
            {"department": DEPARTMENT, "since": (now - _MEMORY).isoformat()},
        ).fetchall()
    return [
        SentAlert(row[0].rpartition("#")[0], row[1], sent_at, row[3] is None)
        for row in rows
        if (sent_at := parse_time(row[2]))
    ]


def is_news(finding: Finding, sent: Sequence[SentAlert], now: datetime) -> bool:
    """False if the owner heard of it within a day, unless it cleared in between."""
    last = next((alert for alert in sent if alert.key == finding.key), None)
    if last is None:
        return True
    if finding.recovers and not last.is_open:
        return True
    return finding.repeats and now - last.sent_at >= REPEAT_AFTER


def record(
    engine: Engine, sent: Iterable[Finding], cleared: Iterable[SentAlert], now: datetime
) -> None:
    """Remember what was sent, and close what has cleared."""
    target = table(engine, "alert_log")
    with engine.begin() as conn:
        for finding in sent:
            _insert(conn, target, finding, now)
        for alert in cleared:
            # The key is compared in full: "source:a" must not close "source:ab".
            conn.execute(
                text(
                    f"UPDATE {target} SET acknowledged_at = :now WHERE department = :department"
                    " AND acknowledged_at IS NULL AND SUBSTR(alert_id, 1, :length) = :start"
                ),
                {
                    "now": now.isoformat(),
                    "department": DEPARTMENT,
                    "start": f"{alert.key}#",
                    "length": len(alert.key) + 1,
                },
            )


def write_problem(engine: Engine) -> str | None:
    """Try a write and undo it. Returns the type of the error, if any."""
    probe = Finding("probe:write", INFO, "probe", recovers=False)
    try:
        with engine.connect() as conn:
            _insert(conn, table(engine, "alert_log"), probe, datetime.now().astimezone())
            conn.rollback()
    except Exception as exc:
        return type(exc).__name__
    return None
