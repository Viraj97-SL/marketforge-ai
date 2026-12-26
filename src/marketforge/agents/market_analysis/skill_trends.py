"""
What changed from one week to the next: skills by share of adverts, roles by number.

Counts come from market.job_weeks, which keeps every week in which an advert was
seen. jobs.scraped_at cannot be used: each run moves it to the current week, so the
week before always looks almost empty and every skill seems to rise.
"""

from __future__ import annotations

from datetime import date
from typing import NamedTuple

from sqlalchemy import text
from sqlalchemy.engine import Connection

from marketforge.memory.skill_rows import found_skills

# Earlier weeks cannot be compared: job_weeks starts on 25 December 2026, and the
# skill rules changed days later, so a skill that is new to the rules would look
# like a rise until most older adverts are gone. A lasting change to the skill
# rules needs a later date here.
COMPARABLE_FROM = date(2027, 1, 11)

RISE = 0.5
FALL = -0.3
MIN_ADVERTS = 10  # in the larger of the two weeks; below this a change is chance
MIN_COVERAGE = 0.5  # smaller week / larger week; less means that the sources differ
MAX_LISTED = 20


class SkillTrends(NamedTuple):
    rising: list[str]
    declining: list[str]
    previous: dict[str, int]


NO_TRENDS = SkillTrends([], [], {})


def _not_merged(prefix: str) -> str:
    """SQL for job_weeks w: leaves out copies. Their weeks are also stored under the kept job."""
    return f"w.job_id NOT IN (SELECT job_id FROM {prefix}jobs WHERE merged_into IS NOT NULL)"


def _as_date(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _skill_counts(conn: Connection, prefix: str, week: date) -> dict[str, int]:
    rows = conn.execute(
        text(f"""
            SELECT js.skill, COUNT(DISTINCT js.job_id)
            FROM {found_skills(not prefix)} js
            JOIN {prefix}job_weeks w ON w.job_id = js.job_id
            WHERE w.week_start = :week AND {_not_merged(prefix)}
            GROUP BY js.skill
        """),
        {"week": str(week)},
    )
    return {skill: count for skill, count in rows}


def _compare(
    current: dict[str, int], previous: dict[str, int], jobs_now: int, jobs_before: int
) -> SkillTrends:
    changes: dict[str, float] = {}
    for skill in current.keys() | previous.keys():
        now, before = current.get(skill, 0), previous.get(skill, 0)
        if max(now, before) >= MIN_ADVERTS:
            changes[skill] = (now / jobs_now) / (before / jobs_before) - 1 if before else 1.0
    by_change = sorted(changes, key=lambda skill: (-changes[skill], skill))
    return SkillTrends(
        rising=[skill for skill in by_change if changes[skill] > RISE][:MAX_LISTED],
        declining=[skill for skill in reversed(by_change) if changes[skill] < FALL][:MAX_LISTED],
        previous=previous,
    )


class _Week(NamedTuple):
    start: date
    jobs: int


def _comparable_weeks(conn: Connection, prefix: str, week: date) -> tuple[_Week, _Week] | None:
    """The latest recorded week up to `week` and the one before, if a comparison is fair."""
    rows = conn.execute(
        text(f"""
            SELECT week_start, COUNT(DISTINCT job_id)
            FROM {prefix}job_weeks w
            WHERE week_start <= :week AND {_not_merged(prefix)}
            GROUP BY week_start ORDER BY week_start DESC LIMIT 2
        """),
        {"week": str(week)},
    )
    recorded = [_Week(_as_date(week_start), jobs) for week_start, jobs in rows]
    if len(recorded) < 2:
        return None
    latest, earlier = recorded
    smaller, larger = sorted((latest.jobs, earlier.jobs))
    if earlier.start < COMPARABLE_FROM or smaller < MIN_COVERAGE * larger:
        return None
    return latest, earlier


def skill_trends(conn: Connection, prefix: str, week: date) -> SkillTrends:
    """Skills whose share of adverts moved clearly. prefix: "market." or ""."""
    weeks = _comparable_weeks(conn, prefix, week)
    if weeks is None:
        return NO_TRENDS
    latest, earlier = weeks
    return _compare(
        _skill_counts(conn, prefix, latest.start),
        _skill_counts(conn, prefix, earlier.start),
        latest.jobs,
        earlier.jobs,
    )


def _role_counts(conn: Connection, prefix: str, week: date) -> dict[str, int]:
    rows = conn.execute(
        text(f"""
            SELECT j.role_category, COUNT(DISTINCT j.job_id)
            FROM {prefix}jobs j
            JOIN {prefix}job_weeks w ON w.job_id = j.job_id
            WHERE w.week_start = :week AND j.role_category IS NOT NULL AND j.merged_into IS NULL
            GROUP BY j.role_category
        """),
        {"week": str(week)},
    )
    return {role: count for role, count in rows}


def role_growth(conn: Connection, prefix: str, week: date) -> dict[str, float]:
    """Change in the number of adverts, in percent, for roles with enough of them."""
    weeks = _comparable_weeks(conn, prefix, week)
    if weeks is None:
        return {}
    now, before = (_role_counts(conn, prefix, week.start) for week in weeks)
    return {
        role: round(100 * (count / before[role] - 1), 1)
        for role, count in now.items()
        if before.get(role, 0) >= MIN_ADVERTS
    }
