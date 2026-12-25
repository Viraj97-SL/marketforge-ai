"""Add a column to a table that already exists, on SQLite and PostgreSQL."""

from __future__ import annotations

import structlog
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

logger = structlog.get_logger(__name__)


def add_missing_column(engine: Engine, table: str, column: str, definition: str) -> None:
    """
    Add the column unless it is there. Names must come from our own code.

    Unlike the older migrations in postgres.py, this has its own transaction and
    raises on failure: saving a job names every column, so a missing one would
    fail every save.
    """
    schema = None if engine.dialect.name == "sqlite" else "market"

    def present() -> bool:
        return column in {c["name"] for c in inspect(engine).get_columns(table, schema=schema)}

    if present():
        return
    target = f"{schema}.{table}" if schema else table
    try:
        with engine.begin() as conn:
            conn.execute(text(f"ALTER TABLE {target} ADD COLUMN {column} {definition}"))
    except Exception:
        if not present():  # another process may have added it in the meantime
            raise
    logger.info("database.column_added", table=table, column=column)


def ensure_board_columns(engine: Engine) -> None:
    """What the board finder needs in company_boards to recheck a board (SPEC-003 FR-8)."""
    moment = "TEXT" if engine.dialect.name == "sqlite" else "TIMESTAMPTZ"
    add_missing_column(engine, "company_boards", "website", "TEXT")
    add_missing_column(engine, "company_boards", "failed_checks", "INTEGER NOT NULL DEFAULT 0")
    add_missing_column(engine, "company_boards", "first_failed_at", moment)
