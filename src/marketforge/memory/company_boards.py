"""
Company job boards, kept in market.company_boards.

The list in connectors/ats/companies.py is the table's first content, and new
entries there are added on the next run. A row is never overwritten, so a board
is paused, or its details corrected, by editing the table. Only boards with
status "active" are read. The finder (SPEC-003 T7, T8) will also use "pending"
for a doubtful match and "lost" for a board that is gone.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import structlog
from sqlalchemy import text

from marketforge.connectors.ats import Board
from marketforge.memory import postgres

logger = structlog.get_logger(__name__)


class CompanyBoardStore:
    def __init__(self) -> None:
        self._engine = postgres.get_sync_engine()
        is_sqlite = self._engine.dialect.name == "sqlite"
        self._table = "company_boards" if is_sqlite else "market.company_boards"

    def seed(self, boards: Sequence[Board]) -> None:
        """Add the boards that are not in the table yet."""
        params = [
            {
                "platform": b.platform,
                "name": b.name,
                "company": b.company,
                "is_startup": b.is_startup,
                "evidence": f"code list, feed answered 200 on {b.checked_on}",
                "checked": b.checked_on.isoformat(),
            }
            for b in boards
        ]
        if not params:
            return
        with self._engine.begin() as conn:
            conn.execute(
                text(f"""
                    INSERT INTO {self._table}
                        (platform, name, company, is_startup, status, evidence, last_checked_at)
                    VALUES
                        (:platform, :name, :company, :is_startup, 'active', :evidence, :checked)
                    ON CONFLICT (platform, name) DO NOTHING
                """),
                params,
            )

    def rows(self) -> list[dict[str, Any]]:
        with self._engine.connect() as conn:
            result = conn.execute(
                text(
                    f"SELECT platform, name, company, is_startup, status FROM {self._table}"
                    " ORDER BY platform, name"
                )
            )
            return [dict(row) for row in result.mappings()]


def _board(row: dict[str, Any]) -> Board | None:
    try:
        return Board(row["platform"], row["name"], row["company"], bool(row["is_startup"]))
    except ValueError as exc:
        logger.warning("company_boards.row_skipped", company=row["company"], error=str(exc))
        return None


def active_boards(code_list: Sequence[Board]) -> tuple[Board, ...]:
    """
    The boards to read this run, in the order of the code list, then the others.

    The order decides which copy of a job is stored when a company has two
    boards, so it must not change between runs. If the table cannot be read, or
    could not be filled, the code list is used.
    """
    try:
        store = CompanyBoardStore()
        store.seed(code_list)
        rows = store.rows()
    except Exception as exc:  # collection must go on without the table
        logger.warning("company_boards.unreadable", using="code list", error=type(exc).__name__)
        return tuple(code_list)
    boards = [b for b in map(_board, (r for r in rows if r["status"] == "active")) if b]
    position = {b.key: n for n, b in enumerate(code_list)}
    return tuple(sorted(boards, key=lambda b: position.get(b.key, len(position))))
