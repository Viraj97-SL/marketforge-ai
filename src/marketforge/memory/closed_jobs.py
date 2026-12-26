"""
Notice when an employer takes a job down (SPEC-004 FR-6).

The only evidence is the employer's own job board: the job's ID is missing from
the full list, before any filter of ours, in two good reads on different days.
A board that fails, an empty board, and absence from Reed or Adzuna prove nothing.
A job that any source shows again after the first such read is open.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime
from typing import Any, NamedTuple

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Connection

from marketforge.connectors.ats import Board
from marketforge.connectors.ats.parsers import FULL_LISTS
from marketforge.memory import postgres

logger = structlog.get_logger(__name__)

NOT_ON_BOARD = "not_on_board"
_OPEN_AGAIN = "missing_since = NULL, closed_on = NULL, closed_reason = NULL"


class _Lists(NamedTuple):
    """What the boards of one run showed, by company and system."""

    ids: Mapping[tuple[str, str], frozenset[str]]

    def shows(self, company: str, source_job_id: str) -> bool | None:
        """Is this ID on the company's board? None when this run cannot tell."""
        for (name, prefix), ids in self.ids.items():
            if name == company and source_job_id.startswith(prefix):
                return source_job_id in ids
        return None


def _lists(boards: Iterable[Board], listed: Mapping[str, frozenset[str]]) -> _Lists:
    """A company with two boards on one system counts only when both were read."""
    found: defaultdict[tuple[str, str], list[frozenset[str] | None]] = defaultdict(list)
    for board in boards:
        if board.platform in FULL_LISTS:
            prefix, _ = FULL_LISTS[board.platform]
            found[board.company, prefix].append(listed.get(board.key))
    return _Lists(
        {
            key: frozenset().union(*(ids for ids in read if ids is not None))
            for key, read in found.items()
            if None not in read
        }
    )


def _moment(value: Any) -> datetime:
    """SQLite gives text, PostgreSQL gives a datetime. All times are UTC."""
    found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


def _tables() -> tuple[str, bool]:
    is_sqlite = postgres.get_sync_engine().dialect.name == "sqlite"
    return ("" if is_sqlite else "market."), is_sqlite


def _board_jobs(conn: Connection, prefix: str) -> dict[str, list[dict[str, Any]]]:
    """Every ID under which a company board showed each stored job."""
    rows = conn.execute(
        text(
            "SELECT s.job_id, s.source_job_id, s.company, j.missing_since, j.closed_on"
            f" FROM {prefix}job_sources s JOIN {prefix}jobs j ON j.job_id = s.job_id"
            " WHERE s.source = 'ats_direct'"
        )
    ).mappings()
    jobs: defaultdict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        jobs[row["job_id"]].append(dict(row))
    return jobs


def _all_boards(conn: Connection, prefix: str) -> list[Board]:
    """Also the paused and lost boards: their jobs are not on the boards that were read."""
    rows = conn.execute(
        text(
            f"SELECT platform, name, company FROM {prefix}company_boards WHERE status <> 'pending'"
        )
    )
    return [Board(platform, name, company) for platform, name, company in rows]


def _note(
    boards: Iterable[Board], listed: Mapping[str, frozenset[str]], now: datetime
) -> Counter[str]:
    prefix, is_sqlite = _tables()
    stamp = now.replace(tzinfo=None).isoformat() if is_sqlite else now.isoformat()
    done: Counter[str] = Counter()
    update = f"UPDATE {prefix}jobs SET {{}} WHERE job_id = :id"
    with postgres.get_sync_engine().begin() as conn:
        known = {board.key: board for board in [*_all_boards(conn, prefix), *boards]}
        lists = _lists(known.values(), listed)
        for job_id, seen_as in _board_jobs(conn, prefix).items():
            shown = [lists.shows(s["company"], s["source_job_id"]) for s in seen_as]
            since, closed = seen_as[0]["missing_since"], seen_as[0]["closed_on"]
            if True in shown:
                if since is not None:
                    conn.execute(text(update.format(_OPEN_AGAIN)), {"id": job_id})
                    done["reopened" if closed else "found_again"] += 1
            elif None in shown:
                done["unknown"] += 1
            elif since is None:
                conn.execute(
                    text(update.format("missing_since = :now")), {"now": stamp, "id": job_id}
                )
                done["missing"] += 1
            elif closed is None and _moment(since).date() < now.date():
                conn.execute(
                    text(update.format("closed_on = :day, closed_reason = :why")),
                    {"day": _moment(since).date().isoformat(), "why": NOT_ON_BOARD, "id": job_id},
                )
                done["closed"] += 1
    return done


def note_boards(
    boards: Iterable[Board], listed: Mapping[str, frozenset[str]], now: datetime | None = None
) -> None:
    """
    Compare stored jobs with the boards of this run. Never raises.

    `listed` holds the IDs on each board that was read in full.
    """
    try:
        done = _note(boards, listed, now or datetime.now(UTC))
    except Exception as exc:
        logger.error("closed_jobs.failed", error=type(exc).__name__)
        return
    logger.info("closed_jobs.checked", boards=len(listed), **done)


def reopen_seen(conn: Connection, prefix: str) -> int:
    """Open every job that a source showed after it went missing from its board."""
    return conn.execute(
        text(
            f"UPDATE {prefix}jobs SET {_OPEN_AGAIN}"
            " WHERE missing_since IS NOT NULL AND scraped_at > missing_since"
        )
    ).rowcount
