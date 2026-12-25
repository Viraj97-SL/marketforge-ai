"""SPEC-004 FR-1 to FR-3, FR-10, FR-12, FR-19: what each source showed, and when."""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

import pytest
from sqlalchemy import Engine, text

from marketforge.agents.data_collection.adzuna_agent import AdzunaConnector
from marketforge.agents.data_collection.persistence import save_collection
from marketforge.agents.data_collection.recruiter_agent import RecruiterBoardsDeepAgent
from marketforge.agents.data_collection.reed_agent import ReedConnector
from marketforge.agents.data_collection.specialist_boards_agent import SpecialistBoardsDeepAgent
from marketforge.connectors.ats import Board, parse_board
from marketforge.memory import job_records
from marketforge.memory import postgres as pg
from marketforge.memory.job_records import JobRecordStore, week_of
from marketforge.models.job import RawJob

Db = tuple[Engine, str]
MONDAY = datetime(2026, 12, 21, 9)
NEXT_WEEK = datetime(2026, 12, 29, 9)


@pytest.fixture(autouse=True)
def empty(db: Db) -> None:
    with db[0].begin() as conn:
        for table in ("job_sources", "job_weeks", "seen_jobs", "weekly_snapshots"):
            conn.execute(text(f"DELETE FROM {db[1]}{table}"))


def rows(db: Db, sql: str) -> list[dict[str, Any]]:
    with db[0].connect() as conn:
        return [dict(r) for r in conn.execute(text(sql.format(p=db[1]))).mappings()]


def reed(number: int = 1, at: datetime = MONDAY, **fields: Any) -> RawJob:
    source = ReedConnector()
    item = {
        "jobId": number,
        "jobTitle": "ML Engineer",
        "employerName": f"Acme {number}",
        "locationName": "London",
        "jobDescription": "Python",
        "date": "20/12/2026",
        "jobUrl": f"https://reed.test/{number}",
        **fields,
    }
    return source.enrich(source._parse(item)).model_copy(update={"scraped_at": at})


def adzuna(number: int = 1, at: datetime = MONDAY, **fields: Any) -> RawJob:
    source = AdzunaConnector()
    item = {
        "id": f"a{number}",
        "title": "ML Engineer",
        "company": {"display_name": f"Acme {number}"},
        "location": {"display_name": "London"},
        "description": "Python",
        "redirect_url": f"https://adzuna.test/{number}",
        **fields,
    }
    return source.enrich(source._parse(item)).model_copy(update={"scraped_at": at})


STATED = {"salary_min": 70000, "salary_max": 80000, "salary_is_predicted": "0"}


def test_pay_from_a_second_source_is_kept_and_credited(db: Db) -> None:
    """AC-1 as far as this release goes: recorded, while the stored job stays as it is."""
    save_collection([reed()], [reed()], "r1")
    save_collection([adzuna(at=NEXT_WEEK, **STATED)], [], "r2")
    [stored] = rows(db, "SELECT job_id, salary_min, salary_basis FROM {p}jobs")
    assert stored == {"job_id": "reed_1", "salary_min": None, "salary_basis": None}
    first, second = rows(db, "SELECT * FROM {p}job_sources ORDER BY source DESC")
    assert (first["job_id"], first["source"], first["source_job_id"]) == ("reed_1",) + (
        "reed",
        "reed_1",
    )
    assert (second["job_id"], second["source"]) == ("reed_1", "adzuna")
    assert (second["salary_min"], second["salary_max"]) == (70000, 80000)
    assert (second["salary_currency"], second["salary_basis"]) == ("GBP", "source_field")
    assert second["url"] == "https://adzuna.test/1"
    assert first["posted_date"] is not None


def test_a_new_job_is_observed_and_its_first_date_never_moves(db: Db) -> None:
    save_collection([reed()], [reed()], "r1")
    save_collection([reed(at=NEXT_WEEK)], [], "r2")
    [job] = rows(db, "SELECT first_seen_at, first_seen_basis, scraped_at FROM {p}jobs")
    [record] = rows(db, "SELECT first_seen_at, first_seen_basis, last_seen_at FROM {p}job_sources")
    assert job["first_seen_basis"] == record["first_seen_basis"] == "observed"
    assert str(job["first_seen_at"])[:10] == str(record["first_seen_at"])[:10] == "2026-12-21"
    assert str(record["last_seen_at"])[:10] == "2026-12-29"


def test_a_job_stored_earlier_only_has_a_limit(db: Db) -> None:
    """FR-2. The row is as the last release wrote it: no first-seen date."""
    save_collection([reed()], [reed()], "r1")
    with db[0].begin() as conn:
        conn.execute(text(f"UPDATE {db[1]}jobs SET first_seen_at = NULL, first_seen_basis = NULL"))
        conn.execute(text(f"DELETE FROM {db[1]}job_sources"))
    save_collection([reed(at=NEXT_WEEK)], [], "r2")
    [record] = rows(db, "SELECT first_seen_basis FROM {p}job_sources")
    [job] = rows(db, "SELECT first_seen_at FROM {p}jobs")
    assert record["first_seen_basis"] == "no_later_than"
    assert job["first_seen_at"] is None


def test_a_past_week_keeps_its_jobs(db: Db) -> None:
    """AC-3: 10 last week and 8 again this week are counted as 10 and 8."""
    ten = [reed(n) for n in range(10)]
    save_collection(ten, ten, "r1")
    save_collection([reed(n, NEXT_WEEK) for n in range(8)], [], "r2")
    save_collection([reed(n, NEXT_WEEK) for n in range(8)], [], "r3")
    counts = rows(
        db, "SELECT week_start, COUNT(*) AS n FROM {p}job_weeks GROUP BY week_start ORDER BY 1"
    )
    assert [(str(r["week_start"])[:10], r["n"]) for r in counts] == [
        ("2026-12-21", 10),
        ("2026-12-28", 8),
    ]


def test_weeks_begin_on_monday() -> None:
    assert week_of(date(2026, 12, 27)) == date(2026, 12, 21)
    assert week_of(date(2026, 12, 28)) == date(2026, 12, 28)


def test_one_posting_found_by_several_queries_is_one_record(db: Db) -> None:
    save_collection([reed(), reed(), adzuna(), adzuna()], [reed()], "r1")
    assert len(rows(db, "SELECT * FROM {p}job_sources")) == 2
    assert len(rows(db, "SELECT * FROM {p}job_weeks")) == 2


def test_a_posting_we_do_not_store_is_only_counted(db: Db) -> None:
    kept, dropped = reed(1), reed(2)
    save_collection([kept, dropped], [kept], "r1")
    assert [r["source_job_id"] for r in rows(db, "SELECT * FROM {p}job_sources")] == ["reed_1"]
    assert JobRecordStore().record([kept, dropped]).unmatched == {"reed": 1}


def test_the_latest_pay_replaces_the_pair_and_silence_changes_nothing(db: Db) -> None:
    """AC-11 in spirit: a minimum is never joined to another sighting's maximum."""
    first = reed(minimumSalary=60000, maximumSalary=70000)
    save_collection([first], [first], "r1")
    save_collection([reed(minimumSalary=65000)], [], "r2")
    [now] = rows(db, "SELECT salary_min, salary_max, posted_date FROM {p}job_sources")
    assert (now["salary_min"], now["salary_max"]) == (65000, None)
    save_collection([reed(date=None)], [], "r3")
    assert rows(db, "SELECT salary_min, salary_max, posted_date FROM {p}job_sources") == [now]


@pytest.mark.parametrize(
    ("flag", "basis"),
    [("1", "estimated"), (True, "estimated"), ("0", "source_field"), (None, "unverified")],
)
def test_predicted_pay_is_recorded_as_estimated(db: Db, flag: Any, basis: str) -> None:
    """AC-14. A predicted amount is kept in the source record only, so it is never published."""
    job = adzuna(salary_min=52000, salary_max=52000, salary_is_predicted=flag)
    save_collection([job], [job], "r1")
    [stored] = rows(db, "SELECT salary_min, salary_currency, salary_basis FROM {p}jobs")
    is_guess = basis == "estimated"
    assert stored["salary_min"] == (None if is_guess else 52000)
    assert stored["salary_basis"] == (None if is_guess else basis)
    [record] = rows(db, "SELECT salary_basis, raw_pay FROM {p}job_sources")
    assert record["salary_basis"] == basis
    raw = record["raw_pay"]
    raw = json.loads(raw) if isinstance(raw, str) else raw
    assert raw["raw"] == {"salary_is_predicted": flag}
    assert raw["low"] == 52000


def test_both_readings_are_kept_when_they_differ(db: Db) -> None:
    """AC-15: the old rule says dollars. The new one reads the pounds next to it."""
    job = reed(jobDescription="Join our $2bn company. Salary £70,000 - £80,000")
    save_collection([job], [job], "r1")
    [stored] = rows(db, "SELECT salary_currency, salary_basis FROM {p}jobs")
    assert stored == {"salary_currency": "USD", "salary_basis": "unverified"}
    [record] = rows(db, "SELECT salary_currency, salary_basis, salary_evidence FROM {p}job_sources")
    assert (record["salary_currency"], record["salary_basis"]) == ("GBP", "advert_text")
    assert "Salary £70,000" in record["salary_evidence"]


def test_unverified_pay_is_settled_when_its_own_source_shows_it_again(db: Db) -> None:
    unknown = adzuna(salary_min=70000, salary_max=80000)
    save_collection([unknown], [unknown], "r1")
    other = reed(minimumSalary=70000, maximumSalary=80000)
    save_collection([other], [], "r2")
    assert rows(db, "SELECT salary_basis FROM {p}jobs") == [{"salary_basis": "unverified"}]
    save_collection([adzuna(**STATED)], [], "r3")
    assert rows(db, "SELECT salary_basis FROM {p}jobs") == [{"salary_basis": "source_field"}]
    # A later change of mind does not take the proof back.
    save_collection([adzuna(**{**STATED, "salary_is_predicted": "1"})], [], "r4")
    assert rows(db, "SELECT salary_basis FROM {p}jobs") == [{"salary_basis": "source_field"}]


def test_pay_that_changed_since_does_not_confirm_the_stored_amount(db: Db) -> None:
    unknown = adzuna(salary_min=70000, salary_max=80000)
    save_collection([unknown], [unknown], "r1")
    save_collection([adzuna(**{**STATED, "salary_max": 90000})], [], "r2")
    assert rows(db, "SELECT salary_basis FROM {p}jobs") == [{"salary_basis": "unverified"}]


def test_every_source_is_read_by_the_same_rule() -> None:
    """FR-11: each connector hands over the right text, and its own fields if it has them."""
    from marketforge.nlp.pay import job_pay

    recruiter = RecruiterBoardsDeepAgent()._parse_result(
        {
            "url": "https://r.test/1",
            "title": "ML Engineer",
            "content": "£500 budget. £50k life cover",
        },
        "Agency",
    )
    assert recruiter is not None
    assert recruiter.salary_min == 50000  # the old reading stays
    assert job_pay(recruiter) is None
    card = '<div class="job-card"><h3>ML Engineer</h3><span class="salary">{}</span></div>'
    parse = SpecialistBoardsDeepAgent()._parse_board
    [box] = parse(card.format("£60k - £80k"), "https://s.test", "B")
    [day] = parse(card.format("£400 per day"), "https://s.test", "B")
    pay = job_pay(box)
    assert pay is not None
    assert (pay.low, pay.high, pay.basis) == (60000, 80000, "advert_text")
    assert job_pay(day) is None


def test_board_pay_fields_and_long_adverts() -> None:
    from marketforge.nlp.pay import job_pay

    lever = {
        "id": "1",
        "text": "ML Engineer",
        "categories": {"location": "London, UK"},
        "hostedUrl": "https://jobs.lever.co/a/1",
        "descriptionPlain": "Python " * 2000 + "Salary: £60,000",
        "salaryRange": {"min": 400, "max": 500, "currency": "GBP", "interval": "per-day-wage"},
    }
    [daily] = parse_board(Board("lever", "a", "A"), [lever])
    assert daily.source_pay is not None
    assert daily.source_pay.raw["feed"]["interval"] == "per-day-wage"  # FR-10
    assert "£60,000" not in daily.description  # cut off when stored
    pay = job_pay(daily)
    assert pay is not None
    assert (pay.low, pay.basis) == (60000, "advert_text")
    lever["salaryRange"] = {
        "min": 9e4,
        "max": 1e5,
        "currency": "USD",
        "interval": "per-year-salary",
    }
    [yearly] = parse_board(Board("lever", "a", "A"), [lever])
    pay = job_pay(yearly)
    assert pay is not None
    assert (pay.low, pay.currency, pay.basis, pay.counts) == (90000, "USD", "source_field", False)


def test_a_failure_here_never_stops_collection(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """NFR-3."""
    with db[0].begin() as conn:
        conn.execute(text(f"ALTER TABLE {db[1]}job_sources RENAME TO hidden"))
    try:
        assert save_collection([reed()], [reed()], "r1").saved == 1
        assert job_records.record_sightings([reed()]).failed == 1
    finally:
        with db[0].begin() as conn:
            conn.execute(text(f"ALTER TABLE {db[1]}hidden RENAME TO job_sources"))

    def down() -> Engine:
        raise RuntimeError("database is down")

    monkeypatch.setattr(pg, "get_sync_engine", down)
    assert job_records.record_sightings([reed()]).failed == 1


async def test_every_snapshot_is_marked_method_1(db: Db, monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-19, for the three places that write snapshots."""
    from marketforge.agents.graphs.market_analysis import compile_snapshot
    from marketforge.agents.market_analysis import lead_agent

    monkeypatch.setattr(lead_agent, "get_sync_engine", lambda: db[0])
    pg.SnapshotStore().upsert_snapshot({"week_start": "2026-12-07"})
    snapshot = {"week_start": "2026-12-14", "role_category": "all", "job_count": 1}
    for key in ("top_skills", "rising_skills", "declining_skills", "top_cities"):
        snapshot[key] = {}
    lead_agent.MarketAnalystLeadAgent()._write_snapshot(
        {
            **snapshot,
            "salary_p25": None,
            "salary_p50": None,
            "salary_p75": None,
            "salary_sample_size": 0,
            "sponsorship_rate": 0,
        }
    )
    expected = 2
    if db[1]:  # its SQL uses NOW(), which SQLite does not have
        await compile_snapshot({"week_start": "2026-12-21"})  # type: ignore[typeddict-item]
        expected = 3
    found = rows(db, "SELECT method_version FROM {p}weekly_snapshots")
    assert found == [{"method_version": 1}] * expected
