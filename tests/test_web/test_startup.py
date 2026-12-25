"""SPEC-005: tracing, query time and the security log in the API process."""

from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import OperationalError

from marketforge.config.settings import settings
from marketforge.web import startup

REPO = Path(__file__).resolve().parents[2]

_PRODUCTION_PROBE = """
import json
from fastapi.testclient import TestClient
import api.main as main
from langchain_core.tracers.context import _tracing_v2_is_enabled
main.limiter.is_allowed = lambda *a, **k: True
client = TestClient(main.app)
paths = ("/openapi.json", "/docs", "/metrics")
print(json.dumps({
    "status": [client.get(path).status_code for path in paths],
    "tracing": _tracing_v2_is_enabled(),
}))
"""


def test_production_process() -> None:
    """No API description, and no tracing although the environment asks for it."""
    env = {
        **os.environ,
        "ENVIRONMENT": "production",
        "ALLOWED_ORIGINS": "https://example.com",
        "LANGSMITH_TRACING": "true",
        "LANGCHAIN_TRACING_V2": "true",
        "LANGCHAIN_API_KEY": "not-real",
    }
    done = subprocess.run(
        [sys.executable, "-c", _PRODUCTION_PROBE],
        cwd=REPO,
        env=env,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert done.returncode == 0, done.stderr[-2000:]
    result = json.loads(done.stdout.strip().splitlines()[-1])
    assert result == {"status": [404, 404, 404], "tracing": False}


def test_tracing_is_turned_off_after_langsmith_has_read_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import langsmith
    from langsmith.utils import get_env_var, tracing_is_enabled

    langsmith.configure(enabled=None)
    for name in startup._TRACING_VARIABLES:
        monkeypatch.setenv(name, "true")
    get_env_var.cache_clear()
    assert tracing_is_enabled() is True
    startup.disable_llm_tracing()
    assert tracing_is_enabled() is False


@pytest.fixture
def postgres() -> Engine:
    url = os.environ.get("TEST_POSTGRES_URL", "")
    if not url:
        pytest.skip("TEST_POSTGRES_URL is not set")
    return create_engine(url, pool_size=1, max_overflow=0)


def test_slow_queries_are_stopped(postgres: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.api, "db_statement_timeout_s", 0.2)
    with postgres.connect() as conn:  # open before the limit is set
        conn.execute(text("SELECT 1"))
    startup.limit_query_time(postgres)
    startup.limit_query_time(postgres)  # harmless when repeated
    for _ in range(2):  # the setting outlives a rollback
        with postgres.connect() as conn, pytest.raises(OperationalError, match="timeout"):
            conn.execute(text("SELECT pg_sleep(5)"))
    postgres.dispose()


def test_sqlite_has_no_time_limit(engine: Engine) -> None:
    startup.limit_query_time(engine)
    with engine.connect() as conn:
        assert conn.execute(text("SELECT 1")).scalar() == 1


async def test_daily_cleaning_goes_on_after_a_failure(
    engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[Engine] = []

    def clean(target: Engine) -> int:
        calls.append(target)
        raise RuntimeError

    monkeypatch.setattr(startup, "_DAY_S", 0)
    monkeypatch.setattr(startup, "clean_security_log", clean)
    task = asyncio.create_task(startup.clean_daily(engine))
    async with asyncio.timeout(5):
        while len(calls) < 2:
            await asyncio.sleep(0.01)
    task.cancel()
    assert calls[0] is engine


def test_startup_sets_the_limits(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> None:
    from fastapi.testclient import TestClient

    import api.main as main

    done: list[str] = []
    monkeypatch.setattr(main, "_get_sbert", lambda: None)
    monkeypatch.setattr(main, "clean_security_log", lambda _engine: done.append("log"))
    monkeypatch.setattr(main, "limit_query_time", lambda _engine: done.append("time"))
    with TestClient(main.app):
        assert done == ["log", "time"]
