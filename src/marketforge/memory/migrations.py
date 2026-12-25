"""
Bring a database up to the schema in postgres.py, or stop with a clear error (SPEC-004 FR-17).

The CREATE TABLE statements are the only list of columns. Whatever an older
database lacks is added: tables, then columns, then indexes. Nothing is dropped,
renamed or rewritten, and nothing is locked when nothing is missing. So the old
code can keep running during a release, and after a rollback.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from contextlib import contextmanager

import structlog
from sqlalchemy import inspect, text
from sqlalchemy.engine import Engine

from marketforge.memory.columns import add_missing_column, run_ddl

logger = structlog.get_logger(__name__)

Columns = dict[str, dict[str, str]]  # table -> column -> definition
_TABLE = re.compile(r"CREATE TABLE IF NOT EXISTS (?:market\.)?(\w+)\s*\((.*)\)\s*$", re.S)
_INDEX = re.compile(r"CREATE INDEX IF NOT EXISTS (\w+)")
_CONSTRAINT = re.compile(r"(?:UNIQUE|PRIMARY KEY|FOREIGN KEY|CHECK|CONSTRAINT)\b", re.I)
_LOCK_ID = 4_004_017  # any number that nothing else in this database uses
_FOR_SQLITE = (
    ("market.", ""),
    ("BIGSERIAL", "INTEGER"),
    ("SERIAL", "INTEGER"),
    ("TIMESTAMPTZ", "TEXT"),
    ("BOOLEAN", "INTEGER"),
    ("JSONB", "TEXT"),
    ("TEXT[]", "TEXT"),
    ("DEFAULT NOW()", "DEFAULT CURRENT_TIMESTAMP"),
    # An expression default needs the outer brackets.
    ("gen_random_uuid()::TEXT", "(lower(hex(randomblob(16))))"),
)


class MigrationError(RuntimeError):
    """The database lacks something the code needs, and it could not be added."""


def statements(ddl: str, dialect: str) -> list[str]:
    """The single statements, without comments, in the words of this database."""
    parts = [part.strip() for part in re.sub(r"--[^\n]*", "", ddl).split(";")]
    found = [part for part in parts if part]
    if dialect != "sqlite":
        return found
    found = [part for part in found if not part.startswith("CREATE SCHEMA")]
    for old, new in _FOR_SQLITE:
        found = [part.replace(old, new) for part in found]
    return found


def _split_columns(body: str) -> Iterator[str]:
    """Split at the commas that are not inside brackets."""
    depth, start = 0, 0
    for position, letter in enumerate(body):
        depth += (letter == "(") - (letter == ")")
        if letter == "," and depth == 0:
            yield body[start:position].strip()
            start = position + 1
    yield body[start:].strip()


def declared_columns(found: list[str]) -> Columns:
    """Every table and column that the CREATE TABLE statements name."""
    tables: Columns = {}
    for statement in found:
        if match := _TABLE.match(statement):
            entries = [e for e in _split_columns(match[2]) if not _CONSTRAINT.match(e)]
            tables[match[1]] = {
                name: " ".join(definition.split())
                for name, definition in (entry.split(None, 1) for entry in entries)
            }
    return tables


def _schema(engine: Engine) -> str | None:
    return None if engine.dialect.name == "sqlite" else "market"


def missing_columns(engine: Engine, declared: Columns) -> list[tuple[str, str]]:
    """(table, column) pairs that the database lacks."""
    live = {
        table: {column["name"] for column in columns}
        for (_, table), columns in inspect(engine).get_multi_columns(schema=_schema(engine)).items()
    }
    return [
        (table, column)
        for table, columns in declared.items()
        for column in columns
        if column not in live.get(table, set())
    ]


@contextmanager
def _one_at_a_time(engine: Engine) -> Iterator[None]:
    """The API and the worker can start together. The lock ends with the connection."""
    if engine.dialect.name != "postgresql":
        yield
        return
    with engine.connect() as conn:
        conn.execute(text("SET LOCAL lock_timeout = '120s'"))
        conn.execute(text(f"SELECT pg_advisory_xact_lock({_LOCK_ID})"))
        yield
        conn.rollback()


def _reason(exc: Exception) -> str:
    """The database's own first line, without the statement or the connection."""
    return str(getattr(exc, "orig", None) or exc).strip().split("\n")[0]


def _add_columns(engine: Engine, declared: Columns) -> None:
    failed = []
    for table, column in missing_columns(engine, declared):
        definition = declared[table][column]
        try:
            add_missing_column(engine, table, column, definition)
        except Exception as exc:
            failed.append(f"{table}.{column} ({_reason(exc)})")
    failed = failed or [f"{t}.{c}" for t, c in missing_columns(engine, declared)]
    if failed:
        raise MigrationError(f"Database columns are missing: {'; '.join(failed)}")


def _add_indexes(engine: Engine, found: list[str]) -> None:
    """Only those that are missing: even a CREATE INDEX that does nothing blocks writes."""
    live = {
        index["name"]
        for indexes in inspect(engine).get_multi_indexes(schema=_schema(engine)).values()
        for index in indexes
    }
    for statement in found:
        match = _INDEX.match(statement)
        if match and match[1] not in live:
            run_ddl(engine, statement)


def migrate(engine: Engine, ddl: str) -> None:
    """Safe to call at every start. Raises when the database cannot be used."""
    found = statements(ddl, engine.dialect.name)
    declared = declared_columns(found)
    with _one_at_a_time(engine):
        missing_tables = {table for table, _ in missing_columns(engine, declared)}
        for statement in found:
            table = _TABLE.match(statement)
            if statement.startswith("CREATE SCHEMA") or (table and table[1] in missing_tables):
                run_ddl(engine, statement)
        _add_columns(engine, declared)
        _add_indexes(engine, found)
