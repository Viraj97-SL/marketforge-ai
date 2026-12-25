"""What the API process sets up before it takes requests, and does once a day."""

from __future__ import annotations

import asyncio
import os
import sys
from typing import Any

import structlog
from sqlalchemy import Engine, event

from marketforge.config.settings import settings
from marketforge.memory.security_log import clean_security_log

logger = structlog.get_logger(__name__)

_TRACING_VARIABLES = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)
_DAY_S = 86_400


def disable_llm_tracing() -> None:
    """
    Turn off LangSmith for this process, whatever the environment says.

    API prompts are built from what visitors type and from their CVs, so they
    must not be copied to a tracing service. The pipeline is not affected.
    """
    for name in _TRACING_VARIABLES:
        os.environ[name] = "false"
    if "langsmith" in sys.modules:
        # Already imported: it has read the environment and keeps what it read.
        import langsmith
        from langsmith.utils import get_env_var

        if forget := getattr(get_env_var, "cache_clear", None):
            forget()
        langsmith.configure(enabled=False)


def _set_statement_timeout(connection: Any, _record: Any) -> None:
    with connection.cursor() as cursor:
        cursor.execute("SELECT set_config('statement_timeout', %s, false)", (_timeout_ms(),))
    connection.commit()  # a rollback would undo the setting


def _timeout_ms() -> str:
    return str(round(settings.api.db_statement_timeout_s * 1_000))


def limit_query_time(engine: Engine) -> None:
    """
    Stop any PostgreSQL query of this process after a few seconds.

    Call it after the tables are created: only later connections are limited.
    """
    if engine.dialect.name != "postgresql":
        return
    if not event.contains(engine, "connect", _set_statement_timeout):
        event.listen(engine, "connect", _set_statement_timeout)
    engine.dispose()  # connections opened before this have no limit


async def clean_daily(engine: Engine) -> None:
    """Apply the retention rule of the security log every day until cancelled."""
    while True:
        await asyncio.sleep(_DAY_S)
        try:
            await asyncio.to_thread(clean_security_log, engine)
        except Exception as exc:
            logger.warning("security_log.clean_failed", error_type=type(exc).__name__)
