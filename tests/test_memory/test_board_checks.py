"""SPEC-003 FR-5 and FR-8: saving matches, rechecks and lost boards, on both databases."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, inspect, text

from marketforge.connectors.ats import Board
from marketforge.memory import postgres as pg
from marketforge.memory.company_boards import Check, CompanyBoardStore

Db = tuple[Engine, str]
START = datetime(2027, 1, 5, 7, tzinfo=UTC)
ACME = Board("lever", "acme", "Acme")
BANK = Board("greenhouse", "bank", "Bank", is_startup=False)


def rows(db: Db, columns: str = "name, status", where: str = "1=1") -> list[tuple[object, ...]]:
    engine, prefix = db
    sql = f"SELECT {columns} FROM {prefix}company_boards WHERE {where} ORDER BY platform, name"
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql))]


def set_status(db: Db, status: str) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE {prefix}company_boards SET status = :s"), {"s": status})


def save(board: Board = ACME, accepted: bool = True, evidence: str = "e") -> bool:
    return CompanyBoardStore().save_match(
        board, accepted=accepted, evidence=evidence, website="https://acme.test"
    )


def check(day: float, answer: Check | None) -> list[str]:
    checks: dict[str, Check] = {ACME.key: answer} if answer else {}
    return CompanyBoardStore().record_checks(checks, START + timedelta(days=day))


def test_a_new_match_is_stored_once(db: Db) -> None:
    assert save()
    assert not save(evidence="again")
    assert not save(Board("lever", "ACME", "Acme"))
    assert not save(accepted=False)
    assert rows(db, "name, company, status, evidence, website") == [
        ("acme", "Acme", "active", "e", "https://acme.test")
    ]


@pytest.mark.parametrize(
    ("status", "accepted", "after"),
    [
        ("pending", True, "active"),
        ("lost", True, "active"),
        ("lost", False, "lost"),
        ("pending", False, "pending"),
        ("paused", True, "paused"),  # the owner said no
        ("active", False, "active"),
    ],
)
def test_what_a_later_match_may_change(db: Db, status: str, accepted: bool, after: str) -> None:
    save(Board("lever", "acme", "Investor"))
    set_status(db, status)
    changed = save(Board("lever", "Acme", "Acme"), accepted)
    assert rows(db) == [("acme", after)]
    assert changed is (status != after)
    assert rows(db, "company") == [("Acme" if changed else "Investor",)]


def test_gone_on_four_checks_over_fourteen_days_is_lost(db: Db) -> None:
    save()
    save(BANK)
    assert [check(day, "gone") for day in (0, 2, 7, 9)] == [[], [], [], []]
    assert check(14, "gone") == ["lever:acme"]
    assert rows(db) == [("bank", "active"), ("acme", "lost")]
    [(evidence,)] = rows(db, "evidence", "status = 'lost'")
    assert evidence == "gone on 5 checks since 2027-01-05"
    assert check(16, "gone") == []


def test_fourteen_days_with_fewer_checks_are_not_enough(db: Db) -> None:
    save()
    assert [check(day, "gone") for day in (0, 7, 14)] == [[], [], []]
    assert check(15, "gone") == ["lever:acme"]


def test_a_server_error_is_no_check_and_an_answer_starts_again(db: Db) -> None:
    save()
    for day in (0, 5, 10, 14, 20):
        assert check(day, None) == []  # 503 each time
    assert rows(db, "status, failed_checks") == [("active", 0)]
    for day in (21, 25, 30):
        check(day, "gone")
    check(34, "ok")
    assert check(36, "gone") == []
    assert rows(db, "status, failed_checks") == [("active", 1)]


def test_lost_companies_wait_their_turn(db: Db) -> None:
    store = CompanyBoardStore()
    for board in (ACME, BANK, Board("ashby", "cleo", "Cleo")):
        save(board)
    set_status(db, "lost")
    store.looked_again(["Acme"], START + timedelta(days=400))
    store.looked_again([], START)
    assert store.lost_companies(5) == [
        ("Bank", "https://acme.test", False),
        ("Cleo", "https://acme.test", True),
        ("Acme", "https://acme.test", True),
    ]
    assert len(store.lost_companies(1)) == 1
    save(Board("workable", "cleo", "Cleo"))
    assert "Cleo" not in [company for company, _, _ in store.lost_companies(5)]


def test_the_columns_are_added_to_an_existing_table(db: Db) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(text(f"DROP TABLE {prefix}company_boards"))
        conn.execute(
            text(
                f"CREATE TABLE {prefix}company_boards (platform TEXT, name TEXT, company TEXT,"
                " is_startup BOOLEAN, status TEXT, evidence TEXT, last_checked_at TIMESTAMP,"
                " added_at TIMESTAMP, PRIMARY KEY (platform, name))"
            )
        )
        conn.execute(
            text(f"INSERT INTO {prefix}company_boards (platform, name) VALUES ('lever', 'acme')")
        )
    pg.init_database()
    pg.init_database()
    assert rows(db, "failed_checks, website, first_failed_at") == [(0, None, None)]
    columns = inspect(engine).get_columns("company_boards", schema=prefix.rstrip(".") or None)
    assert {"website", "failed_checks", "first_failed_at"} <= {c["name"] for c in columns}
    with engine.begin() as conn:  # the next test needs the usual table
        conn.execute(text(f"DROP TABLE {prefix}company_boards"))
    pg.init_database()
