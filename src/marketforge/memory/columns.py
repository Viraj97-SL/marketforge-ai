"""Run one schema change on a database that is in use, on SQLite and PostgreSQL."""

from __future__ import annotations

import re
import time

import structlog
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import OperationalError

logger = structlog.get_logger(__name__)

# An ALTER that waits for a lock makes every later query on that table wait behind
# it. So it gives up early, lets those queries through, and tries again.
LOCK_WAIT = "3s"
LOCK_ATTEMPTS = 8
LOCK_PAUSE_S = 2.0
_LOCK_NOT_AVAILABLE = "55P03"
# Filled in by the database for each new row. Old rows must stay empty, because
# the moment of the migration is not when they were made.
_LIVE_DEFAULT = re.compile(r"\s+DEFAULT\s+(NOW\(\)|CURRENT_TIMESTAMP)", re.I)


def run_ddl(engine: Engine, statement: str) -> None:
    """One statement in its own short transaction."""
    for attempt in range(1, LOCK_ATTEMPTS + 1):
        try:
            with engine.begin() as conn:
                if engine.dialect.name == "postgresql":
                    conn.execute(text(f"SET LOCAL lock_timeout = '{LOCK_WAIT}'"))
                conn.execute(text(statement))
            return
        except OperationalError as exc:
            busy = getattr(exc.orig, "pgcode", None) == _LOCK_NOT_AVAILABLE
            if not busy or attempt == LOCK_ATTEMPTS:
                raise
            logger.warning("database.table_busy", attempt=attempt, statement=statement[:80])
            time.sleep(LOCK_PAUSE_S)


def add_missing_column(engine: Engine, table: str, column: str, definition: str) -> None:
    """
    Add the column unless it is there. Names must come from our own code.

    Raises on failure: saving a job names every column, so a missing one would
    fail every save.
    """
    schema = None if engine.dialect.name == "sqlite" else "market"

    def present() -> bool:
        return column in {c["name"] for c in inspect(engine).get_columns(table, schema=schema)}

    if present():
        return
    target = f"{schema}.{table}" if schema else table
    live = _LIVE_DEFAULT.search(definition)
    try:
        run_ddl(
            engine, f"ALTER TABLE {target} ADD COLUMN {column} {_LIVE_DEFAULT.sub('', definition)}"
        )
    except Exception:
        if not present():  # another process may have added it in the meantime
            raise
    if live and schema:  # SQLite cannot set a default later, and our code does not rely on it
        run_ddl(engine, f"ALTER TABLE {target} ALTER COLUMN {column} SET DEFAULT {live[1]}")
    logger.info("database.column_added", table=table, column=column)


def ensure_board_columns(engine: Engine) -> None:
    """What the board finder needs in company_boards to recheck a board (SPEC-003 FR-8)."""
    moment = "TEXT" if engine.dialect.name == "sqlite" else "TIMESTAMPTZ"
    add_missing_column(engine, "company_boards", "website", "TEXT")
    add_missing_column(engine, "company_boards", "failed_checks", "INTEGER NOT NULL DEFAULT 0")
    add_missing_column(engine, "company_boards", "first_failed_at", moment)
