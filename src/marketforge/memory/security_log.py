"""Retention of market.security_log: hashed addresses only, and rows for 30 days."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import structlog
from sqlalchemy import Engine, text

from marketforge.config.settings import settings
from marketforge.utils.ip_hash import PREFIX, hash_ip

logger = structlog.get_logger(__name__)


def clean_security_log(engine: Engine) -> int:
    """
    Delete rows past the retention time and hash addresses stored in plain form.

    Returns the number of deleted rows. Safe to run from several processes.
    """
    table = "security_log" if engine.dialect.name == "sqlite" else "market.security_log"
    cutoff = datetime.now(UTC) - timedelta(days=settings.api.security_log_days)
    # SQLite compares text, and the rows are written without a time zone.
    before = cutoff.replace(tzinfo=None).isoformat() if table == "security_log" else cutoff
    with engine.begin() as conn:
        deleted = conn.execute(
            text(f"DELETE FROM {table} WHERE logged_at < :before"), {"before": before}
        ).rowcount
        plain = conn.execute(
            text(
                f"SELECT DISTINCT source_ip FROM {table} "
                "WHERE source_ip <> '' AND source_ip NOT LIKE :hashed"
            ),
            {"hashed": f"{PREFIX}%"},
        ).scalars()
        for address in plain.all():
            conn.execute(
                text(f"UPDATE {table} SET source_ip = :hash WHERE source_ip = :address"),
                {"hash": hash_ip(address), "address": address},
            )
    logger.info("security_log.cleaned", deleted=deleted)
    return int(deleted)
