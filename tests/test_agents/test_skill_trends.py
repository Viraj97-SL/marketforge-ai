"""Rising and declining skills come from two recorded weeks (SPEC-007)."""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, timedelta

import pytest
from sqlalchemy import Connection, create_engine, text

from marketforge.agents.market_analysis.skill_trends import (
    COMPARABLE_FROM,
    NO_TRENDS,
    role_growth,
    skill_trends,
)
from marketforge.memory.ranking import ranked

FIRST = COMPARABLE_FROM
SECOND = FIRST + timedelta(weeks=1)


@pytest.fixture
def conn() -> Iterator[Connection]:
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            text("CREATE TABLE job_skills (job_id TEXT, skill TEXT, extraction_method TEXT)")
        )
        connection.execute(text("CREATE TABLE job_weeks (job_id TEXT, source TEXT, week_start)"))
        connection.execute(
            text("CREATE TABLE jobs (job_id TEXT, role_category TEXT, merged_into TEXT)")
        )
        yield connection


def _week(conn: Connection, week: date, jobs: int, skills: dict[str, int]) -> None:
    for number in range(jobs):
        job = f"{week}-{number}"
        for source in ("adzuna", "reed"):  # one advert on two boards counts once
            conn.execute(
                text("INSERT INTO job_weeks VALUES (:j, :s, :w)"),
                {"j": job, "s": source, "w": str(week)},
            )
        for skill, count in skills.items():
            if number < count:
                conn.execute(
                    text("INSERT INTO job_skills VALUES (:j, :s, 'gate1')"), {"j": job, "s": skill}
                )


def test_shares_are_compared_not_counts(conn: Connection) -> None:
    _week(conn, FIRST, 40, {"Python": 30, "RAG": 10, "Hadoop": 20, "Rust": 2})
    _week(conn, SECOND, 80, {"Python": 60, "RAG": 40, "Hadoop": 20, "Rust": 6, "MCP": 12})
    trends = skill_trends(conn, "", SECOND)
    assert trends.rising == ["MCP", "RAG"]
    assert trends.declining == ["Hadoop"]
    assert trends.previous["Python"] == 30


def test_an_early_week_is_not_compared(conn: Connection) -> None:
    _week(conn, FIRST - timedelta(weeks=1), 20, {"RAG": 10})
    _week(conn, FIRST, 20, {"RAG": 20})
    assert skill_trends(conn, "", FIRST) == NO_TRENDS


def test_a_week_with_missing_sources_is_not_compared(conn: Connection) -> None:
    _week(conn, FIRST, 40, {"RAG": 10})
    _week(conn, SECOND, 19, {"RAG": 19})
    assert skill_trends(conn, "", SECOND) == NO_TRENDS


def test_one_recorded_week_gives_no_trends(conn: Connection) -> None:
    _week(conn, FIRST, 40, {"RAG": 40})
    assert skill_trends(conn, "", SECOND) == NO_TRENDS


def _roles(conn: Connection, week: date, roles: dict[str, int]) -> None:
    _week(conn, week, sum(roles.values()), {})
    names = [role for role, count in roles.items() for _ in range(count)]
    for number, role in enumerate(names):
        conn.execute(
            text("INSERT INTO jobs (job_id, role_category) VALUES (:j, :r)"),
            {"j": f"{week}-{number}", "r": role},
        )


def test_role_growth_needs_enough_adverts(conn: Connection) -> None:
    _roles(conn, FIRST, {"data_engineer": 20, "ai_engineer": 40, "nlp_engineer": 2})
    _roles(conn, SECOND, {"data_engineer": 25, "ai_engineer": 30, "nlp_engineer": 8})
    assert role_growth(conn, "", SECOND) == {"data_engineer": 25.0, "ai_engineer": -25.0}


def test_a_repaired_source_is_not_growth(conn: Connection) -> None:
    _roles(conn, FIRST, {"data_engineer": 12})
    _roles(conn, SECOND, {"data_engineer": 200})
    assert role_growth(conn, "", SECOND) == {}


def test_ranked_puts_the_largest_first() -> None:
    assert list(ranked({"AWS": 2, "C++": 9, "Python": 9})) == ["C++", "Python", "AWS"]
    assert ranked(None) == {}
