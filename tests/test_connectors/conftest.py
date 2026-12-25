"""Give each connector test its own empty database, so no test reads another's boards."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import create_engine

from marketforge.memory import postgres


@pytest.fixture(autouse=True)
def empty_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    engine = create_engine(f"sqlite:///{tmp_path / 'connectors.db'}")
    monkeypatch.setattr(postgres, "get_sync_engine", lambda: engine)
    yield
    engine.dispose()
