"""An initialised database for each store test, on SQLite and PostgreSQL."""

from __future__ import annotations

import os
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from marketforge.memory import postgres as pg


def _postgres_url() -> str:
    url = os.environ.get("TEST_POSTGRES_URL", "")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    target = make_url(url)
    if target.host not in ("localhost", "127.0.0.1") or not (target.database or "").endswith(
        "_test"
    ):
        pytest.fail("TEST_POSTGRES_URL must be a local database whose name ends in _test")
    return url


@pytest.fixture(params=["sqlite", "postgresql"])
def db(
    request: pytest.FixtureRequest, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> Iterator[tuple[Engine, str]]:
    """(engine, table prefix). The PostgreSQL run empties the tables it uses."""
    sqlite = request.param == "sqlite"
    engine = create_engine(f"sqlite:///{tmp_path / 'store.db'}" if sqlite else _postgres_url())
    prefix = "" if sqlite else "market."
    monkeypatch.setattr(pg, "get_sync_engine", lambda: engine)
    pg.init_database()
    with engine.begin() as conn:
        for table in ("job_skills", "jobs", "company_boards"):
            conn.execute(text(f"DELETE FROM {prefix}{table}"))
    yield engine, prefix
    engine.dispose()
