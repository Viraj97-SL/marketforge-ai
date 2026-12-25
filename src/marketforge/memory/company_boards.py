"""
Company job boards, kept in market.company_boards.

The list in connectors/ats/companies.py is the table's first content, and new
entries there are added on the next run. A row is never overwritten by the list,
so a board is paused, or its details corrected, by editing the table. Only boards
with status "active" are read. The finder (SPEC-003 T7, T8) adds "pending" for a
doubtful match and "lost" for a board that is gone. The owner accepts a pending
board by setting it to "active" and refuses it by setting it to "paused"; the
finder never changes a paused row.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

import structlog
from sqlalchemy import Connection, text

from marketforge.connectors.ats import Board
from marketforge.memory import postgres

logger = structlog.get_logger(__name__)

Check = Literal["ok", "gone"]
LOST_AFTER_CHECKS = 4
LOST_AFTER = timedelta(days=14)


def _moment(value: Any) -> datetime:
    """SQLite gives text and PostgreSQL a datetime."""
    found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return found if found.tzinfo else found.replace(tzinfo=UTC)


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
                    "SELECT platform, name, company, is_startup, status, website"
                    f" FROM {self._table}"
                    " ORDER BY platform, name"
                )
            )
            return [dict(row) for row in result.mappings()]

    def save_match(self, board: Board, *, accepted: bool, evidence: str, website: str) -> bool:
        """
        Store what the finder found. True when the board is new, or read again.

        A row that is active or paused stays as it is. A pending or lost one
        changes only when its board is now accepted.
        """
        values = {
            "platform": board.platform,
            "name": board.name,
            "company": board.company,
            "startup": board.is_startup,
            "status": "active" if accepted else "pending",
            "evidence": evidence,
            "website": website,
            "now": datetime.now(UTC).isoformat(),
        }
        with self._engine.begin() as conn:
            # Job systems ignore the case of a name in a link; the table does not.
            stored = conn.execute(
                text(
                    f"SELECT name, status FROM {self._table}"
                    " WHERE platform = :platform AND LOWER(name) = LOWER(:name)"
                ),
                values,
            ).first()
            if stored is None:
                self._insert_match(conn, values)
                return True
            if not accepted or stored.status not in ("pending", "lost"):
                return False
            self._accept_match(conn, {**values, "name": stored.name})
            return True

    def _insert_match(self, conn: Connection, values: dict[str, Any]) -> None:
        conn.execute(
            text(f"""
                INSERT INTO {self._table}
                    (platform, name, company, is_startup, status, evidence, website,
                     last_checked_at)
                VALUES
                    (:platform, :name, :company, :startup, :status, :evidence, :website, :now)
            """),
            values,
        )

    def _accept_match(self, conn: Connection, values: dict[str, Any]) -> None:
        conn.execute(
            text(f"""
                UPDATE {self._table}
                SET company = :company, is_startup = :startup, status = 'active',
                    evidence = :evidence, website = :website, last_checked_at = :now,
                    failed_checks = 0, first_failed_at = NULL
                WHERE platform = :platform AND name = :name
            """),
            values,
        )

    def record_checks(self, checks: Mapping[str, Check], now: datetime) -> list[str]:
        """
        Note which boards answered and which are gone. Returns those now lost.

        Boards that failed in another way, such as with a 503, are not in
        `checks`: that says nothing about whether the board still exists.
        """
        by_key = [dict(zip(("platform", "name"), key.split(":", 1), strict=True)) for key in checks]
        stamped = [{**key, "now": now.isoformat()} for key in by_key]
        good = [k for k, check in zip(stamped, checks.values(), strict=True) if check == "ok"]
        gone = [k for k, check in zip(stamped, checks.values(), strict=True) if check == "gone"]
        where = "WHERE platform = :platform AND name = :name AND status = 'active'"
        with self._engine.begin() as conn:
            if good:
                conn.execute(
                    text(
                        f"UPDATE {self._table} SET last_checked_at = :now, failed_checks = 0,"
                        f" first_failed_at = NULL {where}"
                    ),
                    good,
                )
            if gone:
                conn.execute(
                    text(
                        f"UPDATE {self._table} SET last_checked_at = :now,"
                        " failed_checks = failed_checks + 1,"
                        f" first_failed_at = COALESCE(first_failed_at, :now) {where}"
                    ),
                    gone,
                )
            return self._mark_lost(conn, now)

    def lost_companies(self, limit: int) -> list[tuple[str, str, bool]]:
        """(company, website, is_startup) without another board, longest waiting first."""
        with self._engine.connect() as conn:
            found = conn.execute(
                text(f"""
                    SELECT company, MAX(website) AS website, MAX(CAST(is_startup AS INTEGER)) AS new
                    FROM {self._table}
                    WHERE status = 'lost' AND company NOT IN (
                        SELECT company FROM {self._table} WHERE status IN ('active', 'pending'))
                    GROUP BY company
                    ORDER BY MAX(last_checked_at), company
                    LIMIT :limit
                """),
                {"limit": limit},
            )
            return [(row.company, row.website or "", bool(row.new)) for row in found]

    def looked_again(self, companies: Sequence[str], now: datetime) -> None:
        """Move these lost companies to the end of the queue."""
        params = [{"company": company, "now": now.isoformat()} for company in companies]
        if params:
            with self._engine.begin() as conn:
                conn.execute(
                    text(
                        f"UPDATE {self._table} SET last_checked_at = :now"
                        " WHERE status = 'lost' AND company = :company"
                    ),
                    params,
                )

    def _mark_lost(self, conn: Connection, now: datetime) -> list[str]:
        failing = conn.execute(
            text(
                f"SELECT platform, name, failed_checks, first_failed_at FROM {self._table}"
                " WHERE status = 'active' AND failed_checks >= :checks"
            ),
            {"checks": LOST_AFTER_CHECKS},
        ).all()
        lost = [row for row in failing if now - _moment(row.first_failed_at) >= LOST_AFTER]
        for row in lost:
            conn.execute(
                text(
                    f"UPDATE {self._table} SET status = 'lost', evidence = :evidence"
                    " WHERE platform = :platform AND name = :name"
                ),
                {
                    "evidence": f"gone on {row.failed_checks} checks since "
                    f"{_moment(row.first_failed_at):%Y-%m-%d}",
                    "platform": row.platform,
                    "name": row.name,
                },
            )
        return [f"{row.platform}:{row.name}" for row in lost]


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
