"""Read what the checks need from the database, on SQLite and PostgreSQL."""

from __future__ import annotations

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Engine

from marketforge.monitoring.schedule import SCHEDULE

_RUNS_WINDOW = timedelta(days=70)  # two monthly runs
RECENT_JOBS = timedelta(days=7)
# Shorter texts have too few words to find skills in (`worker.py` agrees).
MIN_DESCRIPTION = 150
# Run names used before `monitored_run()`, and by the local Airflow DAGs.
_OLD_RUN_NAMES = {"dag_ingest_primary": "ingest"}


@dataclass(frozen=True)
class Run:
    run_id: str
    job: str
    status: str
    started_at: datetime
    jobs_seen: int = 0
    jobs_new: int = 0
    llm_cost_usd: float = 0.0
    llm_calls: int | None = None  # None: this run did not record it
    errors: tuple[str, ...] = ()


@dataclass(frozen=True)
class SourceReport:
    status: str
    reason: str
    count: int
    last_run: datetime
    paused_until: datetime | None
    history: tuple[int, ...]  # yields of earlier runs, without this one


@dataclass(frozen=True)
class SkillCoverage:
    jobs: int
    without_skills: int


@dataclass(frozen=True)
class Snapshot:
    week_start: date
    job_count: int
    computed_at: datetime | None


def parse_time(value: object) -> datetime | None:
    """A time in UTC. SQLite returns text, and our stores write UTC without saying so."""
    if isinstance(value, str):
        try:
            value = datetime.fromisoformat(value)
        except ValueError:
            return None
    if not isinstance(value, datetime):
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def decode_json(value: object, default: Any) -> Any:
    """JSONB arrives decoded, and SQLite's TEXT does not."""
    decoded = json.loads(value) if isinstance(value, str) else value
    return decoded if isinstance(decoded, type(default)) else default


def table(engine: Engine, name: str) -> str:
    return name if engine.dialect.name == "sqlite" else f"market.{name}"


def _rows(engine: Engine, sql: str, **params: Any) -> Sequence[Mapping[str, Any]]:
    with engine.connect() as conn:
        return [dict(row) for row in conn.execute(text(sql), params).mappings()]


def _to_run(row: Mapping[str, Any]) -> Run | None:
    started = parse_time(row["started_at"])
    if started is None:
        return None
    name = str(row["dag_name"])
    calls = decode_json(row["metadata"], {}).get("llm_calls")
    return Run(
        run_id=str(row["run_id"]),
        job=_OLD_RUN_NAMES.get(name, name.removeprefix("worker_")),
        status=str(row["status"]),
        started_at=started,
        jobs_seen=row["jobs_scraped"] or 0,
        jobs_new=row["jobs_new"] or 0,
        llm_cost_usd=row["llm_cost_usd"] or 0.0,
        llm_calls=calls if isinstance(calls, int) else None,
        errors=tuple(str(error) for error in decode_json(row["errors"], [])),
    )


def read_runs(engine: Engine, now: datetime) -> list[Run]:
    """Recent runs, newest first."""
    rows = _rows(
        engine,
        "SELECT run_id, dag_name, status, started_at, jobs_scraped, jobs_new,"
        f" llm_cost_usd, errors, metadata FROM {table(engine, 'pipeline_runs')}"
        " WHERE started_at >= :since ORDER BY started_at DESC",
        since=(now - _RUNS_WINDOW).isoformat(),
    )
    return [run for run in map(_to_run, rows) if run]


def last_successes(runs: Sequence[Run]) -> dict[str, datetime | None]:
    done: dict[str, datetime | None] = dict.fromkeys(SCHEDULE)
    for run in reversed(runs):
        if run.status == "success" and run.job in done:
            done[run.job] = run.started_at
    return done


def read_sources(engine: Engine) -> dict[str, SourceReport]:
    """The last outcome of each job source, as saved by source_health."""
    rows = _rows(
        engine,
        f"SELECT adaptive_params FROM {table(engine, 'agent_state')} WHERE agent_id = :id",
        id="data_collection_lead_v1",
    )
    params = decode_json(rows[0]["adaptive_params"], {}) if rows else {}
    yields = params.get("source_yields", {})
    reports = {}
    for name, health in params.get("source_health", {}).items():
        last_run = parse_time(health.get("last_run"))
        if last_run is None:
            continue
        reports[name] = SourceReport(
            status=health["status"],
            reason=health.get("reason", ""),
            count=health["count"],
            last_run=last_run,
            paused_until=parse_time(health.get("retry_after")),
            history=tuple(yields.get(name, [])[:-1]),
        )
    return reports


def read_skill_coverage(engine: Engine, now: datetime) -> SkillCoverage:
    """Recent jobs with a full description, and how many have no skill found in it."""
    jobs, skills = table(engine, "jobs"), table(engine, "job_skills")
    [row] = _rows(
        engine,
        "SELECT COUNT(*) AS jobs, COALESCE(SUM(CASE WHEN EXISTS ("
        f" SELECT 1 FROM {skills} s WHERE s.job_id = j.job_id"
        " AND s.extraction_method <> 'role_inference') THEN 0 ELSE 1 END), 0) AS missing"
        f" FROM {jobs} j WHERE j.scraped_at >= :since"
        " AND LENGTH(TRIM(COALESCE(j.description, ''))) >= :shortest",
        since=(now - RECENT_JOBS).isoformat(),
        shortest=MIN_DESCRIPTION,
    )
    return SkillCoverage(int(row["jobs"]), int(row["missing"]))


def read_snapshots(engine: Engine) -> list[Snapshot]:
    """The latest weekly snapshots over all roles, newest first."""
    rows = _rows(
        engine,
        f"SELECT week_start, job_count, computed_at FROM {table(engine, 'weekly_snapshots')}"
        " WHERE role_category = 'all' ORDER BY week_start DESC LIMIT 5",
    )
    return [
        Snapshot(
            week_start=date.fromisoformat(str(row["week_start"])[:10]),
            job_count=row["job_count"] or 0,
            computed_at=parse_time(row["computed_at"]),
        )
        for row in rows
    ]
