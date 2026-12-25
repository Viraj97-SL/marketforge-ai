"""Read the database and run every check, each on its own."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Engine

from marketforge.config.settings import settings
from marketforge.memory import postgres
from marketforge.monitoring import checks
from marketforge.monitoring.alert_log import write_problem
from marketforge.monitoring.external import read_external
from marketforge.monitoring.findings import CRITICAL, WARNING, Assessment, Finding
from marketforge.monitoring.readings import (
    last_successes,
    read_runs,
    read_skill_coverage,
    read_snapshots,
    read_sources,
)

logger = structlog.get_logger(__name__)

Check = Callable[[Engine, datetime], list[Finding] | None]

# By the family that each check's keys start with.
CHECKS: dict[str, Check] = {
    "late": lambda e, now: checks.check_late(last_successes(read_runs(e, now)), now),
    "stuck": lambda e, now: checks.check_stuck(read_runs(e, now), now),
    "failed": lambda e, now: checks.check_failed(read_runs(e, now)),
    "source": lambda e, now: checks.check_sources(read_sources(e), now),
    "drop": lambda e, now: checks.check_drops(read_sources(e), now),
    "collection": lambda e, now: checks.check_collection(read_sources(e), read_runs(e, now)),
    "skills": lambda e, now: checks.check_skills(read_skill_coverage(e, now)),
    "snapshot": lambda e, now: checks.check_snapshots(read_snapshots(e), now),
    "llm": lambda e, now: checks.check_llm(
        read_runs(e, now), read_skill_coverage(e, now), settings.llm.cost_cap_usd
    ),
    "external": lambda e, now: checks.check_external(read_external(e), now),
    "alert_log": lambda e, now: checks.check_alert_log(write_problem(e)),
}


def _connect() -> Engine:
    engine = postgres.get_sync_engine()
    with engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    return engine


def _unreachable(exc: Exception) -> Assessment:
    message = (
        f"The database cannot be read ({type(exc).__name__}), so nothing else could be checked. "
        "Check the PostgreSQL service in Railway."
    )
    return Assessment((Finding("database:down", CRITICAL, message),), frozenset())


def assess(now: datetime) -> Assessment:
    """Run all checks. One that breaks is itself a finding and stops no other."""
    try:
        engine = _connect()
    except Exception as exc:
        return _unreachable(exc)
    findings: list[Finding] = []
    judged = {"database"}
    for family, check in CHECKS.items():
        broken = f"check-{family}"
        try:
            found = check(engine, now)
        except Exception as exc:
            logger.error("monitoring.check_failed", check=family, error=type(exc).__name__)
            message = (
                f"The '{family}' check could not run ({type(exc).__name__}), so problems there "
                "would go unseen. This is a fault in our own code or tables."
            )
            findings.append(Finding(f"{broken}:error", WARNING, message))
            continue
        judged.add(broken)
        if found is not None:
            judged.add(family)
            findings += found
    return Assessment(tuple(findings), frozenset(judged))
