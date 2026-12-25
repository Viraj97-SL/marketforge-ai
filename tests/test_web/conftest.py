"""The API on an empty SQLite database, with its own request counts."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine

import api.main as main
from marketforge.memory import postgres, redis_cache


@pytest.fixture
def engine(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Engine]:
    engine = create_engine(f"sqlite:///{tmp_path / 'api.db'}")
    monkeypatch.setattr(postgres, "_sync_engine", engine)
    postgres.init_database()
    yield engine
    engine.dispose()


@pytest.fixture
def client(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setattr(redis_cache, "get_redis", lambda: None)
    monkeypatch.setattr(redis_cache.RateLimiter, "_fallback", {})
    main._health.clear()
    return TestClient(main.app, raise_server_exceptions=False)
