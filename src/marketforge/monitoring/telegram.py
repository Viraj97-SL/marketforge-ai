"""
Send one message through the Telegram Bot API.

The request address contains the bot token. Errors are therefore logged by type
only, never by their text, and no exception leaves this module.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from functools import lru_cache
from typing import Any

import httpx
import structlog

from marketforge.config.settings import settings
from marketforge.utils.logger import quiet_http_loggers, redact_text

logger = structlog.get_logger(__name__)

MAX_LENGTH = 4096  # Telegram counts UTF-16 units, so most emoji count twice
_CUT_MARK = "\n[cut]"
_TIMEOUT_S = 10.0
_RETRY_DELAY_S = 2.0
_MAX_WAIT_S = 60.0  # a longer wait is not worth holding the worker for


class _NotSentError(Exception):
    """Holds a reason that is safe to log, and the wait before a retry, if any."""

    def __init__(self, reason: str, retry_in: float | None = None) -> None:
        super().__init__(reason)
        self.reason, self.retry_in = reason, retry_in


def text_length(text: str) -> int:
    """Length as Telegram counts it."""
    return len(text.encode("utf-16-le", "replace")) // 2


def _fit(text: str) -> str:
    if text_length(text) <= MAX_LENGTH:
        return text
    room = (MAX_LENGTH - len(_CUT_MARK)) * 2
    return text.encode("utf-16-le")[:room].decode("utf-16-le", "ignore") + _CUT_MARK


def _clean(text: str, token: str) -> str:
    """Valid Unicode, without secrets, within the limit."""
    valid = text.encode("utf-8", "replace").decode().replace("\x00", "")
    return _fit(redact_text(valid.replace(token, "[REDACTED]")).strip())


@lru_cache(maxsize=1)
def log_not_configured() -> None:
    """Say it once per process, not once per message."""
    logger.warning("telegram.not_configured", needs="TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID")


def _retry_after(response: httpx.Response) -> float | None:
    try:
        wait = response.json()["parameters"]["retry_after"]
    except (ValueError, KeyError, TypeError):
        return None
    if isinstance(wait, bool) or not isinstance(wait, int | float):
        return None
    return float(wait) if 0 <= wait <= _MAX_WAIT_S else None


def _post(client: httpx.Client, token: str, body: dict[str, Any]) -> None:
    try:
        response = client.post(f"https://api.telegram.org/bot{token}/sendMessage", json=body)
    except httpx.TransportError as exc:
        raise _NotSentError(type(exc).__name__, _RETRY_DELAY_S) from None
    code = response.status_code
    if code == 429:
        raise _NotSentError("HTTP 429", _retry_after(response))
    if code >= 500:
        raise _NotSentError(f"HTTP {code}", _RETRY_DELAY_S)
    if code != 200:  # a wrong token or chat: trying again cannot help
        raise _NotSentError(f"HTTP {code}")
    try:
        accepted = response.json()["ok"] is True
    except (ValueError, KeyError, TypeError):
        accepted = False
    if not accepted:
        raise _NotSentError("unexpected reply", _RETRY_DELAY_S)


def _post_with_retry(
    client: httpx.Client, token: str, body: dict[str, Any], sleep: Callable[[float], None]
) -> None:
    try:
        _post(client, token, body)
    except _NotSentError as first:
        if first.retry_in is None:
            raise
        sleep(first.retry_in)
        _post(client, token, body)


def send_message(
    text: str,
    *,
    transport: httpx.BaseTransport | None = None,
    sleep: Callable[[float], None] = time.sleep,
) -> bool:
    """Send plain text. True only if Telegram accepted it. Never raises."""
    token = settings.monitoring.telegram_bot_token.get_secret_value().strip()
    chat_id = settings.monitoring.telegram_chat_id.strip()
    if not token or not chat_id:
        log_not_configured()
        return False
    quiet_http_loggers()  # httpx logs whole addresses at INFO
    try:
        message = _clean(text, token)
        if not message:
            return False
        body = {
            "chat_id": chat_id,
            "text": message,
            "link_preview_options": {"is_disabled": True},
        }
        with httpx.Client(timeout=_TIMEOUT_S, transport=transport) as client:
            _post_with_retry(client, token, body, sleep)
    except _NotSentError as exc:
        logger.error("telegram.not_sent", reason=exc.reason)
        return False
    except Exception as exc:
        logger.error("telegram.not_sent", reason=type(exc).__name__)
        return False
    return True
