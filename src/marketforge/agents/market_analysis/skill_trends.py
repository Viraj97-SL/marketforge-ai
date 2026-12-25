"""
Which skills appear in a clearly larger or smaller share of adverts than a week before.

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
MIN_COVERAGE = 0.5  # adverts compared with the week before; less means missing sources
MAX_LISTED = 20


class SkillTrends(NamedTuple):
    rising: list[str]
    declining: list[str]
    previous: dict[str, int]


NO_TRENDS = SkillTrends([], [], {})


def _as_date(value: object) -> date:
    return value if isinstance(value, date) else date.fromisoformat(str(value)[:10])


def _skill_counts(conn: Connection, prefix: str, week: date) -> dict[str, int]:
    rows = conn.execute(
        text(f"""
            SELECT js.skill, COUNT(DISTINCT js.job_id)
            FROM {found_skills(not prefix)} js
            JOIN {prefix}job_weeks w ON w.job_id = js.job_id
            WHERE w.week_start = :week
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


def skill_trends(conn: Connection, prefix: str, week: date) -> SkillTrends:
    """Compare the two latest recorded weeks up to `week`. prefix: "market." or ""."""
    rows = conn.execute(
        text(f"""
            SELECT week_start, COUNT(DISTINCT job_id)
            FROM {prefix}job_weeks
            WHERE week_start <= :week
            GROUP BY week_start ORDER BY week_start DESC LIMIT 2
        """),
        {"week": str(week)},
    )
    recorded = [(_as_date(week_start), jobs) for week_start, jobs in rows]
    if len(recorded) < 2:
        return NO_TRENDS
    (latest, jobs_now), (earlier, jobs_before) = recorded
    if earlier < COMPARABLE_FROM or jobs_now < MIN_COVERAGE * jobs_before:
        return NO_TRENDS
    return _compare(
        _skill_counts(conn, prefix, latest),
        _skill_counts(conn, prefix, earlier),
        jobs_now,
        jobs_before,
    )
