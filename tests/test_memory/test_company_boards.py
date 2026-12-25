"""SPEC-003 FR-7: company boards live in a table, with the code list as a fallback."""

from __future__ import annotations

from collections.abc import MutableMapping
from typing import Any

import pytest
import structlog
from sqlalchemy import Engine, text
from structlog.testing import LogCapture

from marketforge.connectors.ats import BOARDS, Board
from marketforge.memory import company_boards
from marketforge.memory import postgres as pg
from marketforge.memory.company_boards import active_boards

Db = tuple[Engine, str]
Logs = list[MutableMapping[str, Any]]
CODE_LIST = (
    Board("greenhouse", "cleo", "Cleo"),
    Board("ashby", "cleo-2", "Cleo"),
    Board("lever", "bank", "Bank", is_startup=False),
)


@pytest.fixture
def logs(monkeypatch: pytest.MonkeyPatch) -> Logs:
    """Log entries. capture_logs() misses them once another test has set up logging."""
    capture = LogCapture()
    logger = structlog.wrap_logger(
        None, processors=[capture], wrapper_class=structlog.make_filtering_bound_logger(0)
    )
    monkeypatch.setattr(company_boards, "logger", logger)
    return capture.entries


def run(db: Db, sql: str) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(text(sql.format(t=f"{prefix}company_boards")))


def rows(db: Db, sql: str) -> list[tuple[object, ...]]:
    engine, prefix = db
    with engine.connect() as conn:
        return [tuple(r) for r in conn.execute(text(sql.format(t=f"{prefix}company_boards")))]


def test_the_code_list_is_the_first_content(db: Db) -> None:
    assert active_boards(BOARDS) == BOARDS
    [(count,)] = rows(db, "SELECT COUNT(*) FROM {t} WHERE status = 'active'")
    assert count == len(BOARDS)
    [(evidence, checked, added)] = rows(
        db, "SELECT evidence, last_checked_at, added_at FROM {t} WHERE name = 'luminance-1'"
    )
    assert "2026-12-25" in str(evidence)
    assert str(checked).startswith("2026-12-25")
    assert added is not None


def test_order_and_startup_flag_survive(db: Db) -> None:
    """The first copy of a job on two boards is the one stored, so order matters."""
    boards = active_boards(CODE_LIST)
    assert boards == CODE_LIST
    assert [b.is_startup for b in boards] == [True, True, False]


def test_seeding_again_changes_nothing_the_owner_edited(db: Db) -> None:
    active_boards(CODE_LIST)
    run(db, "UPDATE {t} SET status = 'paused', evidence = 'by hand' WHERE name = 'cleo-2'")
    boards = active_boards(CODE_LIST)
    assert [b.name for b in boards] == ["cleo", "bank"]
    assert rows(db, "SELECT status, evidence FROM {t} WHERE name = 'cleo-2'") == [
        ("paused", "by hand")
    ]
    assert rows(db, "SELECT COUNT(*) FROM {t}") == [(3,)]


def test_board_added_to_the_table_is_used_without_a_code_change(db: Db) -> None:
    active_boards(CODE_LIST)
    run(db, "INSERT INTO {t} (platform, name, company) VALUES ('workable', 'new-1', 'New')")
    run(
        db,
        "INSERT INTO {t} (platform, name, company, status)"
        " VALUES ('workable', 'maybe', 'Maybe', 'pending')",
    )
    assert active_boards(CODE_LIST) == (*CODE_LIST, Board("workable", "new-1", "New"))


def test_unusable_row_is_skipped_with_a_warning(db: Db, logs: Logs) -> None:
    active_boards(CODE_LIST)
    run(db, "INSERT INTO {t} (platform, name, company) VALUES ('workable', '../x', 'Bad')")
    run(db, "INSERT INTO {t} (platform, name, company) VALUES ('workday', 'x', 'Bad')")
    assert active_boards(CODE_LIST) == CODE_LIST
    assert [e["event"] for e in logs].count("company_boards.row_skipped") == 2


def test_all_boards_paused_is_respected(db: Db) -> None:
    active_boards(CODE_LIST)
    run(db, "UPDATE {t} SET status = 'paused'")
    assert active_boards(CODE_LIST) == ()


def test_missing_table_falls_back_to_the_code_list(db: Db, logs: Logs) -> None:
    run(db, "DROP TABLE {t}")
    assert active_boards(CODE_LIST) == CODE_LIST
    warnings = [e for e in logs if e["log_level"] == "warning"]
    assert "company_boards.unreadable" in {e["event"] for e in warnings}


def test_unreachable_database_falls_back_to_the_code_list(monkeypatch: pytest.MonkeyPatch) -> None:
    def down() -> Engine:
        raise RuntimeError("database is down")

    monkeypatch.setattr(pg, "get_sync_engine", down)
    assert active_boards(CODE_LIST) == CODE_LIST
