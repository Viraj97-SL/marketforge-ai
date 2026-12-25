"""Decide which findings are news, put them in one message and remember them."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

import structlog

from marketforge.config.settings import settings
from marketforge.memory import postgres
from marketforge.monitoring import alert_log, telegram
from marketforge.monitoring.alert_log import SentAlert
from marketforge.monitoring.findings import CRITICAL, INFO, WARNING, Assessment, Finding
from marketforge.utils.logger import redact_text

logger = structlog.get_logger(__name__)

_ICONS = {CRITICAL: "\N{LARGE RED CIRCLE}", WARNING: "\N{LARGE ORANGE CIRCLE}"}
_ICONS[INFO] = "\N{LARGE BLUE CIRCLE}"
_ROOM_FOR_FOOTER = 200
_MAX_LINE = 600


@dataclass(frozen=True)
class News:
    fresh: list[Finding]
    cleared: list[SentAlert]
    known: int  # findings that were sent within the last day


@dataclass(frozen=True)
class Digest:
    """A message, and what it has room for. Only that may be marked as sent."""

    text: str
    fresh: list[Finding]
    cleared: list[SentAlert]


def app_name() -> str:
    """Says which environment is speaking, unless it is production."""
    return "MarketForge" if settings.is_production else f"MarketForge ({settings.environment})"


def pick_news(assessment: Assessment, sent: Sequence[SentAlert], now: datetime) -> News:
    present = {finding.key for finding in assessment.findings}
    fresh = [f for f in assessment.findings if alert_log.is_news(f, sent, now)]
    cleared = {
        alert.key: alert
        for alert in reversed(sent)
        if alert.is_open
        and alert.key not in present
        and alert.key.partition(":")[0] in assessment.judged
    }
    known = len(assessment.findings) - len(fresh)
    return News(sorted(fresh, key=lambda f: f.severity), list(cleared.values()), known)


def _line(icon: str, message: str) -> str:
    return f"{icon} {redact_text(message)[:_MAX_LINE]}"


def render(headline: str, news: News) -> Digest:
    """Worst first, as many as fit. What does not fit is counted at the end."""
    lines = [headline]
    room = telegram.MAX_LENGTH - _ROOM_FOR_FOOTER - telegram.text_length(headline)

    def add(line: str) -> bool:
        nonlocal room
        room -= telegram.text_length(line) + 2
        if room >= 0:
            lines.append(line)
        return room >= 0

    fresh = [f for f in news.fresh if add(_line(_ICONS[f.severity], f.message))]
    tick = "\N{WHITE HEAVY CHECK MARK} Recovered:"
    cleared = [a for a in news.cleared if add(_line(tick, a.message[:200]))]
    left_out = len(news.fresh) + len(news.cleared) - len(fresh) - len(cleared)
    if left_out:
        lines.append(f"{left_out} more did not fit. Run `python -m marketforge.monitoring check`.")
    if news.known:
        lines.append(f"Known problems that have not changed since the last message: {news.known}.")
    return Digest("\n\n".join(lines), fresh, cleared)


def _read_sent(now: datetime) -> list[SentAlert]:
    try:
        return alert_log.read_sent(postgres.get_sync_engine(), now)
    except Exception as exc:  # better to repeat a message than to lose it
        logger.error("monitoring.alert_log_unreadable", error=type(exc).__name__)
        return []


def _remember(digest: Digest, now: datetime) -> None:
    try:
        alert_log.record(postgres.get_sync_engine(), digest.fresh, digest.cleared, now)
    except Exception as exc:
        logger.error("monitoring.alert_log_write_failed", error=type(exc).__name__)


def deliver(assessment: Assessment, now: datetime, headline: str | None = None) -> bool:
    """
    Send what is new. With a headline a message is always sent.

    False means that Telegram did not take it. Nothing is then marked as sent,
    so the next run tries again.
    """
    news = pick_news(assessment, _read_sent(now), now)
    if not headline and not news.fresh and not news.cleared:
        return True
    digest = render(headline or f"{app_name()}: checks", news)
    if not telegram.send_message(digest.text):
        logger.error("monitoring.not_delivered", findings=[f.key for f in news.fresh][:20])
        return False
    _remember(digest, now)
    return True
