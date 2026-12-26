"""SPEC-004 FR-6, FR-8, FR-10 and FR-16: merged copies, closed jobs and the open list."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

import api.main as main
from marketforge.agents.market_analysis.skill_trends import _role_counts, _skill_counts
from marketforge.connectors.adverts import shown_jobs
from marketforge.connectors.ats import Board, listed_ids
from marketforge.memory import closed_jobs, job_upkeep, redis_cache
from marketforge.memory.closed_jobs import note_boards
from marketforge.memory.job_records import week_of
from marketforge.memory.job_upkeep import job_key, tidy_jobs

Db = tuple[Engine, str]
NOW = datetime.now(UTC).replace(hour=12, minute=0, second=0, microsecond=0)
DAY = timedelta(days=1)
GH = Board("greenhouse", "acme", "Acme AI")
LV = Board("lever", "acme", "Acme AI")


@pytest.fixture(autouse=True)
def clean(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    engine, prefix = db
    monkeypatch.setattr(redis_cache, "get_redis", lambda: None)
    monkeypatch.setattr(redis_cache.RateLimiter, "_fallback", {})
    with engine.begin() as conn:
        for table in ("job_sources", "job_weeks"):
            conn.execute(text(f"DELETE FROM {prefix}{table}"))


def _stamp(moment: datetime) -> str:
    return moment.replace(tzinfo=None).isoformat()


def add(db: Db, job_id: str, source: str = "reed", seen: datetime = NOW, **fields: Any) -> None:
    engine, prefix = db
    row = {
        "job_id": job_id, "dedup_hash": f"h-{job_id}", "run_id": "r", "title": "ML Engineer",
        "company": "Acme Ltd", "location": "London", "source": source, "scraped_at": _stamp(seen),
        "url": f"https://jobs.example/{job_id}", "role_category": "ml_engineer", **fields,
    }  # fmt: skip
    record = {
        "job_id": job_id, "source": source, "source_job_id": job_id, "company": row["company"],
        "first_seen_at": _stamp(seen), "first_seen_basis": "observed",
        "last_seen_at": _stamp(seen),
    }  # fmt: skip
    week = {
        "job_id": job_id, "source": source, "week_start": str(week_of(seen.date())),
        "first_seen_at": _stamp(seen), "last_seen_at": _stamp(seen),
    }  # fmt: skip
    with engine.begin() as conn:
        for table, values in (("jobs", row), ("job_sources", record), ("job_weeks", week)):
            names = ", ".join(values)
            conn.execute(
                text(f"INSERT INTO {prefix}{table} ({names}) VALUES (:{', :'.join(values)})"),
                values,
            )


def stored(db: Db, job_id: str) -> dict[str, Any]:
    engine, prefix = db
    with engine.connect() as conn:
        row = conn.execute(
            text(f"SELECT * FROM {prefix}jobs WHERE job_id = :id"), {"id": job_id}
        ).mappings()
        return dict(row.one())


def seen_again(db: Db, job_id: str, moment: datetime) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(
            text(f"UPDATE {prefix}jobs SET scraped_at = :at WHERE job_id = :id"),
            {"at": _stamp(moment), "id": job_id},
        )


def shown(db: Db) -> set[str]:
    engine, prefix = db
    with engine.connect() as conn:
        return set(conn.execute(text(f"SELECT job_id FROM {shown_jobs(not prefix)} j")).scalars())


# ── Merging ───────────────────────────────────────────────────────────────────


def test_the_same_job_on_two_sources_is_shown_once_and_nothing_is_deleted(db: Db) -> None:
    add(db, "adz", "adzuna", company="ACME Limited", location="London, UK")
    add(db, "reed", "reed")
    tidy_jobs(NOW)
    assert shown(db) == {"reed"}
    assert stored(db, "adz")["merged_into"] == "reed"


@pytest.mark.parametrize(
    "other",
    [
        {"title": "Senior ML Engineer"},
        {"location": "UK"},
        {"location": "Manchester"},
        {"company": "Unknown"},
        {"company": "Acme Health"},
        {"salary_min": 90_000, "salary_max": 99_000},
        {"split_from": "reed"},
        {"seen": NOW - 30 * DAY},
        {"source": "reed"},
    ],
    ids=str,
)
def test_doubtful_pairs_stay_separate(db: Db, other: dict[str, Any]) -> None:
    add(db, "reed", salary_min=50_000, salary_max=60_000)
    add(db, "other", **{"source": "adzuna", **other})
    tidy_jobs(NOW)
    assert shown(db) == {"reed", "other"}


def test_nobody_can_say_which_of_two_vacancies_a_third_advert_means(db: Db) -> None:
    add(db, "reed1")
    add(db, "reed2")
    add(db, "adz", "adzuna")
    tidy_jobs(NOW)
    assert len(shown(db)) == 3


@pytest.mark.parametrize(("one", "other"), [("C++ Engineer", "C Engineer"), ("C#", "C++")])
def test_titles_that_differ_by_a_sign_are_different(one: str, other: str) -> None:
    job = {"company": "Acme", "location": "London"}
    assert job_key({**job, "title": one}) != job_key({**job, "title": other})


def test_the_kept_job_takes_pay_as_a_whole_and_says_from_where(db: Db) -> None:
    add(db, "reed", salary_min=70_000, salary_max=80_000, salary_basis="advert_text")
    add(db, "adz", "adzuna", salary_min=75_000, salary_basis="source_field",
        posted_date="2026-12-01")  # fmt: skip
    tidy_jobs(NOW)
    kept = stored(db, "reed")
    assert (kept["salary_min"], kept["salary_max"], kept["salary_basis"]) == (
        75_000, None, "source_field",
    )  # fmt: skip
    assert str(kept["posted_date"]) == "2026-12-01"
    origin = kept["field_sources"]
    origin = json.loads(origin) if isinstance(origin, str) else origin
    assert origin == {"pay": "adz", "posted_date": "adz"}


def test_a_guessed_amount_is_never_taken_over(db: Db) -> None:
    add(db, "reed")
    add(db, "adz", "adzuna", salary_min=75_000, salary_max=75_000, salary_basis="estimated")
    tidy_jobs(NOW)
    assert shown(db) == {"reed"}
    assert stored(db, "reed")["salary_min"] is None


def test_the_employers_own_board_takes_over_with_all_copies(db: Db) -> None:
    add(db, "adz", "adzuna")
    add(db, "reed")
    tidy_jobs(NOW)
    add(db, "gh_1", "ats_direct")
    tidy_jobs(NOW)
    assert shown(db) == {"gh_1"}
    assert {stored(db, j)["merged_into"] for j in ("adz", "reed")} == {"gh_1"}


def test_a_kept_job_is_as_fresh_as_its_copies_and_counts_in_their_weeks(db: Db) -> None:
    engine, prefix = db
    add(db, "reed")
    add(db, "adz", "adzuna")
    with engine.begin() as conn:
        for job in ("reed", "adz"):
            conn.execute(
                text(
                    f"INSERT INTO {prefix}job_skills (job_id, skill, extraction_method)"
                    " VALUES (:j, 'Python', 'gate1')"
                ),
                {"j": job},
            )
    tidy_jobs(NOW)
    later = NOW + 7 * DAY
    seen_again(db, "adz", later)
    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {prefix}job_weeks (job_id, source, week_start, first_seen_at,"
                " last_seen_at) VALUES ('adz', 'adzuna', :week, :at, :at)"
            ),
            {"week": str(week_of(later.date())), "at": _stamp(later)},
        )
    tidy_jobs(later)
    assert str(stored(db, "reed")["scraped_at"])[:10] == str(later.date())
    with engine.connect() as conn:
        for week in (week_of(NOW.date()), week_of(later.date())):
            assert _role_counts(conn, prefix, week) == {"ml_engineer": 1}
            assert _skill_counts(conn, prefix, week) == {"Python": 1}


def test_a_failure_does_not_stop_collection(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    def broken(*_: Any) -> None:
        raise RuntimeError

    monkeypatch.setattr(job_upkeep, "merge_copies", broken)
    monkeypatch.setattr(closed_jobs, "_note", broken)
    tidy_jobs(NOW)
    note_boards([GH], {}, NOW)


# ── Closing ───────────────────────────────────────────────────────────────────


@pytest.fixture
def board_job(db: Db) -> Db:
    add(db, "gh_1", "ats_direct", company="Acme AI", seen=NOW - 3 * DAY)
    return db


WITHOUT, WITH = {GH.key: frozenset({"gh_2"})}, {GH.key: frozenset({"gh_1", "gh_2"})}


def test_two_good_reads_on_different_days_close_a_job(board_job: Db) -> None:
    note_boards([GH], WITHOUT, NOW)
    note_boards([GH], WITHOUT, NOW + timedelta(hours=3))
    assert stored(board_job, "gh_1")["closed_on"] is None
    note_boards([GH], WITHOUT, NOW + 2 * DAY)
    job = stored(board_job, "gh_1")
    assert (str(job["closed_on"]), job["closed_reason"]) == (str(NOW.date()), "not_on_board")
    assert shown(board_job) == {"gh_1"}  # what was counted stays counted


@pytest.mark.parametrize("failed", [{}, {LV.key: frozenset({"lv_1"})}])
def test_a_board_that_was_not_read_proves_nothing(board_job: Db, failed: Any) -> None:
    for day in range(10):
        note_boards([GH, LV], failed, NOW + day * DAY)
    assert stored(board_job, "gh_1")["missing_since"] is None


def test_a_company_with_two_boards_needs_both(board_job: Db) -> None:
    second = Board("greenhouse", "acme-research", "Acme AI")
    for day in range(3):
        note_boards([GH, second], WITHOUT, NOW + day * DAY)
    assert stored(board_job, "gh_1")["missing_since"] is None


def test_a_paused_board_of_the_same_company_counts_as_not_read(board_job: Db) -> None:
    engine, prefix = board_job
    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {prefix}company_boards (platform, name, company, status)"
                " VALUES ('greenhouse', 'acmeuk', 'Acme AI', 'paused')"
            )
        )
    for day in range(3):
        note_boards([GH], WITHOUT, NOW + day * DAY)
    assert stored(board_job, "gh_1")["missing_since"] is None


def test_other_sources_and_older_ids_never_close(db: Db) -> None:
    add(db, "reed_1", company="Acme AI")
    add(db, "ats_9", "ats_direct", company="Acme AI", title="Data Scientist")
    for day in range(10):
        note_boards([GH], WITHOUT, NOW + day * DAY)
        tidy_jobs(NOW + day * DAY)
    assert all(stored(db, job)["missing_since"] is None for job in ("reed_1", "ats_9"))


def test_a_closed_job_opens_again_on_its_board_or_on_another_source(board_job: Db) -> None:
    for reappears in ("board", "source"):
        note_boards([GH], WITHOUT, NOW)
        note_boards([GH], WITHOUT, NOW + DAY)
        assert stored(board_job, "gh_1")["closed_on"] is not None
        if reappears == "board":
            note_boards([GH], WITH, NOW + 2 * DAY)
        else:
            seen_again(board_job, "gh_1", NOW + 2 * DAY)
            tidy_jobs(NOW + 2 * DAY)
        job = stored(board_job, "gh_1")
        assert job["missing_since"] is None and job["closed_on"] is None


def test_a_copy_that_is_still_advertised_keeps_the_job_open(board_job: Db) -> None:
    seen_again(board_job, "gh_1", NOW)
    add(board_job, "adz", "adzuna", company="Acme AI")
    tidy_jobs(NOW)
    for day in range(2, 6, 2):
        note_boards([GH], WITHOUT, NOW + day * DAY)
        seen_again(board_job, "adz", NOW + day * DAY + timedelta(minutes=5))
        tidy_jobs(NOW + day * DAY)
        assert stored(board_job, "gh_1")["closed_on"] is None


def test_ids_come_from_the_whole_board_or_not_at_all() -> None:
    cook = {"id": 7, "title": "Cook", "location": {"name": "Paris"}}
    assert listed_ids(GH, {"jobs": [cook]}) == {"gh_7"}
    assert listed_ids(LV, [{"id": "a"}]) == {"lv_a"}
    assert listed_ids(Board("ashby", "x", "X"), {"jobs": [{"id": "b"}]}) == {"ash_b"}
    assert listed_ids(GH, {"jobs": []}) is None
    assert listed_ids(GH, {"jobs": [cook, {"title": "no id"}]}) is None
    assert listed_ids(Board("workable", "x", "X"), {"jobs": [{"shortcode": "1"}]}) is None


# ── The API ───────────────────────────────────────────────────────────────────


def test_the_jobs_api_can_show_open_jobs_only(db: Db) -> None:
    add(db, "fresh", title="A")
    add(db, "old", title="B", seen=NOW - 61 * DAY)
    add(db, "gone", title="C", closed_on=str(date.today()))
    visitor = {"X-Forwarded-For": f"status-{db[1]}"}
    client = TestClient(main.app, headers=visitor)

    def ids(query: str) -> dict[str, str]:
        reply = client.get(f"/api/v1/jobs{query}").json()
        assert reply["total"] == len(reply["jobs"])
        return {job["job_id"]: job["status"] for job in reply["jobs"]}

    everything = {"fresh": "open", "old": "unconfirmed", "gone": "closed"}
    assert ids("") == ids("?status=all") == everything
    assert ids("?status=open") == {"fresh": "open"}
    assert ids("?status=closed") == {"gone": "closed"}
    assert client.get("/api/v1/jobs?status=x").status_code == 422
