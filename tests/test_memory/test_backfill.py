"""SPEC-004 FR-18: older jobs get records, in a way that can be repeated and undone."""

from __future__ import annotations

import json
from typing import Any

import pytest
from sqlalchemy import Engine, text

from marketforge.agents.data_collection.persistence import save_collection
from marketforge.memory import backfill
from marketforge.memory import postgres as pg
from marketforge.models.job import RawJob
from marketforge.nlp.taxonomy import detect_salary_currency, extract_salary

Db = tuple[Engine, str]
TABLES = ("job_skills", "jobs", "job_sources", "job_weeks", "backfill_log", "seen_jobs")
SEEN = "2026-12-22T10:00:00"


def run(db: Db, sql: str, **params: Any) -> None:
    with db[0].begin() as conn:
        conn.execute(text(sql.format(p=db[1])), params)


def rows(db: Db, sql: str) -> list[dict[str, Any]]:
    with db[0].connect() as conn:
        return [dict(r) for r in conn.execute(text(sql.format(p=db[1]))).mappings()]


def everything(db: Db, *tables: str) -> str:
    """The content of the tables, to compare before and after."""
    wanted = tables or tuple(t for t in TABLES if t != "backfill_log")
    return json.dumps({t: sorted(map(str, rows(db, f"SELECT * FROM {{p}}{t}"))) for t in wanted})


@pytest.fixture(autouse=True)
def empty(db: Db) -> None:
    for table in (*TABLES, "pipeline_runs"):
        run(db, f"DELETE FROM {{p}}{table}")


def older_job(db: Db, job_id: str, **fields: Any) -> RawJob:
    """A job as the last release stored it."""
    job = RawJob.model_validate(
        {
            "job_id": job_id,
            "title": "ML Engineer",
            "company": job_id,
            "location": "London",
            "url": f"https://x.test/{job_id}",
            "source": "reed",
            "scraped_at": SEEN,
            **fields,
        }
    )
    pg.JobStore().upsert_job(job, "run1")
    run(
        db,
        "UPDATE {p}jobs SET first_seen_at = NULL, first_seen_basis = NULL, salary_basis = NULL"
        " WHERE job_id = :id",
        id=job_id,
    )
    return job


def apply(db: Db, batch: str = "b1") -> backfill.Report:
    return backfill.run(db[0], batch)


def test_first_seen_is_the_earliest_trace_and_only_a_limit(db: Db) -> None:
    traced = older_job(db, "traced")
    older_job(db, "plain")
    run(db, "INSERT INTO {p}pipeline_runs (run_id, dag_name, started_at)"
            " VALUES ('run1', 'x', '2026-12-20T08:00:00')")  # fmt: skip
    run(db, "INSERT INTO {p}job_skills (job_id, skill, extracted_at)"
            " VALUES ('traced', 'Python', '2026-12-05T08:00:00'),"
            " ('traced', 'SQL', '2026-12-12T08:00:00')")  # fmt: skip
    run(db, "INSERT INTO {p}seen_jobs (dedup_hash, job_id, title, company, source, first_seen)"
            " VALUES (:h, 'traced', 't', 'c', 's', '2026-12-10 08:00:00')",
        h=traced.dedup_hash)  # fmt: skip
    report = apply(db)
    found = {r["job_id"]: r for r in rows(db, "SELECT * FROM {p}jobs")}
    assert str(found["traced"]["first_seen_at"])[:10] == "2026-12-05"
    assert str(found["plain"]["first_seen_at"])[:10] == "2026-12-20"
    assert {r["first_seen_basis"] for r in found.values()} == {"no_later_than"}
    assert report.first_seen_from == {"skill_extraction": 1, "its_run": 1}
    assert {str(r["scraped_at"])[:10] for r in found.values()} == {"2026-12-22"}


def test_each_job_gets_one_source_record_and_one_week(db: Db) -> None:
    older_job(db, "a", description="Python", posted_date="2026-12-01")
    apply(db)
    [source] = rows(db, "SELECT * FROM {p}job_sources")
    assert (source["job_id"], source["source"], source["source_job_id"]) == ("a", "reed", "a")
    assert (source["description"], str(source["posted_date"])[:10]) == ("Python", "2026-12-01")
    assert (source["recorded_by"], source["first_seen_basis"]) == ("backfill", "no_later_than")
    [week] = rows(db, "SELECT * FROM {p}job_weeks")
    assert (str(week["week_start"])[:10], week["recorded_by"]) == ("2026-12-21", "backfill")


def pay_case(source: str, words: str = "", *pay: Any, job_id: str = "x") -> dict[str, Any]:
    """Pay as the last release stored it: the source's, or else read by the old rule."""
    low, high = pay or extract_salary(words)
    return {
        "job_id": job_id,
        "source": source,
        "description": words,
        "salary_min": low,
        "salary_max": high,
        "salary_currency": detect_salary_currency(words),
    }


@pytest.mark.parametrize(
    ("job", "basis"),
    [
        (pay_case("reed", "Salary £60,000 - £75,000 plus car allowance"), "advert_text"),
        (pay_case("reed", "Salary up to £80,000"), "advert_text"),
        (pay_case("reed", "£50k life cover"), "unverified"),
        (pay_case("reed", "Up to £500 budget for your home office"), "unverified"),
        (pay_case("reed", "Great team", 60000, 70000), "source_field"),
        (pay_case("reed", "Great team", 450, 500), "unverified"),  # a day rate
        (pay_case("reed", "Our $2bn company", 60000, 70000), "unverified"),
        (pay_case("adzuna", "Great team", 60000, 70000), "unverified"),
        (pay_case("adzuna", "Salary of £70,000"), "advert_text"),
        (pay_case("ats_direct", "Python", 60000, 70000, job_id="ash_1"), "source_field"),
        (pay_case("ats_direct", "Python", 60000, 70000, job_id="gh_1"), "unverified"),
        (
            pay_case("recruiter_boards", "Salary from £50,000\n\n£50k life cover", 50000, 50000),
            "unverified",
        ),
        (pay_case("reed", "Great team"), None),
    ],
)
def test_stored_pay_is_judged_and_never_changed(db: Db, job: dict[str, Any], basis: Any) -> None:
    older_job(db, **job)
    amounts = "SELECT salary_min, salary_max, salary_currency, salary_midpoint FROM {p}jobs"
    before = rows(db, amounts)
    apply(db)
    assert rows(db, amounts) == before
    assert rows(db, "SELECT salary_basis FROM {p}jobs") == [{"salary_basis": basis}]
    assert rows(db, "SELECT salary_basis FROM {p}job_sources") == [{"salary_basis": basis}]


def some_jobs(db: Db) -> list[RawJob]:
    return [
        older_job(db, **pay_case("reed", "Salary of £70,000", job_id="r1")),
        older_job(db, **pay_case("adzuna", "Great", 60000, 70000, job_id="a1")),
        older_job(db, **pay_case("reed", "Great team", job_id="r2")),
    ]


def test_a_dry_run_reports_and_writes_nothing(db: Db, capsys: pytest.CaptureFixture[str]) -> None:
    some_jobs(db)
    before = everything(db)
    assert backfill.main([]) == 0
    assert everything(db) == before
    assert rows(db, "SELECT * FROM {p}backfill_log") == []
    shown = capsys.readouterr().out
    assert "Jobs read: 3" in shown
    assert "a1  60000.0 to 70000.0 GBP" in shown
    assert "Dry run: nothing was changed." in shown


def test_the_second_run_changes_nothing_and_undo_restores_everything(
    db: Db, capsys: pytest.CaptureFixture[str]
) -> None:
    """AC-20."""
    some_jobs(db)
    before = everything(db)
    assert backfill.main(["--apply"]) == 0
    after = everything(db)
    assert after != before
    [batch] = {r["batch"] for r in rows(db, "SELECT batch FROM {p}backfill_log")}
    assert f"--undo {batch}" in capsys.readouterr().out
    assert apply(db, "b2").changes == {}
    assert everything(db) == after
    assert backfill.main(["--undo", batch]) == 0
    assert everything(db) == before
    assert backfill.main(["--undo", batch]) == 1  # nothing left to undo
    assert apply(db, "b3").changes
    assert everything(db) == after


def test_undo_keeps_what_collection_has_written_since(db: Db) -> None:
    job, *_ = some_jobs(db)
    apply(db)
    again = job.model_copy(update={"scraped_at": job.scraped_at.replace(day=23)})
    save_collection([again], [], "r9")
    undone, kept = backfill.Writer(db[0]).undo("b1")
    assert kept == 2  # the source record and the week of the job that was seen again
    assert undone > 0
    assert [r["job_id"] for r in rows(db, "SELECT job_id FROM {p}job_sources")] == ["r1"]
    assert [r["recorded_by"] for r in rows(db, "SELECT recorded_by FROM {p}job_weeks")] == [
        "collection"
    ]


def test_a_job_seen_again_before_the_backfill_gets_its_earlier_limit(db: Db) -> None:
    """The release records first, and the backfill may only run days later."""
    job = older_job(db, "a")
    run(db, "INSERT INTO {p}pipeline_runs (run_id, dag_name, started_at)"
            " VALUES ('run1', 'x', '2026-12-08T08:00:00')")  # fmt: skip
    save_collection([job], [], "r2")
    before = everything(db)
    # Its week is recorded already.
    assert apply(db).changes == {"jobs: filled in": 1, "job_sources: filled in": 1}
    [source] = rows(db, "SELECT * FROM {p}job_sources")
    assert str(source["first_seen_at"])[:10] == "2026-12-08"
    assert source["recorded_by"] == "collection"
    backfill.Writer(db[0]).undo("b1")
    assert everything(db) == before


def test_new_jobs_are_left_alone(db: Db) -> None:
    job = older_job(db, "a").model_copy(update={"job_id": "new", "company": "New"})
    run(db, "DELETE FROM {p}jobs")
    save_collection([job], [job], "r1")
    assert apply(db).changes == {}


def test_a_gap_filled_by_someone_else_meanwhile_is_not_overwritten(db: Db) -> None:
    older_job(db, "a")
    writer = backfill.Writer(db[0])
    [change, source, week] = _plan(db)
    run(db, "UPDATE {p}jobs SET first_seen_at = '2020-01-01T00:00:00'")
    with db[0].begin() as conn:
        assert not writer.apply(conn, "b", change)
        assert writer.apply(conn, "b", source)
        assert not writer.apply(conn, "b", source)
        assert writer.apply(conn, "b", week)
    assert len(rows(db, "SELECT * FROM {p}backfill_log")) == 2


def _plan(db: Db) -> list[backfill.Change]:
    with db[0].connect() as conn:
        [job] = conn.execute(text(backfill._jobs_sql(db[1]))).mappings()
        return backfill.plan_job(dict(job), backfill.Records.read(conn, db[1]))


def test_a_job_without_any_date_is_left_out(db: Db) -> None:
    older_job(db, "a")
    run(db, "UPDATE {p}jobs SET scraped_at = NULL")
    assert apply(db).changes == {}
    assert backfill._moment("not a date") is None


def test_undo_refuses_a_log_that_is_not_ours(db: Db) -> None:
    run(
        db,
        "INSERT INTO {p}backfill_log (batch, table_name, row_key, column_name, changed_at)"
        " VALUES ('b', 'jobs', :key, 'title = 1 --', '2026-12-22T10:00:00')",
        key='{"job_id": "a"}',
    )
    with pytest.raises(ValueError, match="unexpected"):
        backfill.Writer(db[0]).undo("b")


def test_a_database_that_is_not_ready_is_reported(
    db: Db, capsys: pytest.CaptureFixture[str]
) -> None:
    run(db, "DROP TABLE {p}job_weeks")
    assert backfill.main(["--apply"]) == 2
    assert "job_weeks" in capsys.readouterr().out
    pg.init_database()
