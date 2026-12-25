"""When each set of official statistics was last known to be current."""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import text
from sqlalchemy.engine import Engine

from marketforge.monitoring.readings import decode_json, parse_time, table

_TABLES = {
    "ONS vacancies": "external_ons_vacancies",
    "sponsor register": "external_sponsor_matches",
    "ONS ASHE salaries": "external_ashe_salary",
    "graduate employment": "external_grad_employment",
    "graduate numbers": "external_grad_headcount",
}
# ASHE is yearly. Its agent stops early when it has this year's figures, so the
# rows stay old although nothing is wrong. Its last good check counts instead.
_SKIPS_WHEN_CURRENT = {"ONS ASHE salaries": "ashe_salary_benchmark_v1"}


def _last_good_check(engine: Engine, agent_id: str) -> datetime | None:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                f"SELECT last_run_at, reflection_log FROM {table(engine, 'agent_state')}"
                " WHERE agent_id = :id"
            ),
            {"id": agent_id},
        ).fetchone()
    log = decode_json(row[1], []) if row else []
    if row is None or not log or log[-1].get("quality") != "good":
        return None
    return parse_time(row[0])


def read_external(engine: Engine) -> dict[str, datetime | None]:
    """Dataset name to the time it was last current, or None if it was never loaded."""
    current: dict[str, datetime | None] = {}
    for label, name in _TABLES.items():
        with engine.connect() as conn:
            sql = text(f"SELECT MAX(fetched_at) FROM {table(engine, name)}")
            fetched = parse_time(conn.execute(sql).scalar())
        agent_id = _SKIPS_WHEN_CURRENT.get(label)
        checked = _last_good_check(engine, agent_id) if agent_id and fetched else None
        current[label] = max(filter(None, (fetched, checked)), default=None)
    return current
