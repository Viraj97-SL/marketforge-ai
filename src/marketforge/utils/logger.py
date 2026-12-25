"""MarketForge AI — Structured Logging."""
from __future__ import annotations

import logging
import re
from typing import Any

import structlog

from marketforge.config.settings import settings

_REDACTED = "[REDACTED]"

# A field is secret if any "_"-separated segment of its name is one of these.
# Segment matching keeps e.g. `tokens_used` / `cache_key` readable.
_SECRET_SEGMENTS = frozenset({
    "password", "passwd", "secret", "token", "apikey", "authorization", "credential", "credentials",
})

# Two-word names, matched anywhere in the field name (e.g. `adzuna_app_id`).
_SECRET_NAMES = ("api_key", "app_key", "app_id")

# Secrets embedded in free text (event strings, error messages, tracebacks).
# Each pattern keeps group "keep" and replaces the rest of the match.
_TEXT_SECRET_PATTERNS = (
    # scheme://user:password@host
    re.compile(r"(?P<keep>[a-z][a-z0-9+.-]*://[^:/@\s]*:)[^@\s]+(?=@)", re.IGNORECASE),
    # ?key=… / &api_key=… / &access_token=…  (Gemini REST passes the key as ?key=)
    re.compile(
        r"(?P<keep>[?&](?:key|api_key|apikey|token|access_token|password)=)[^&\s\"']+",
        re.IGNORECASE,
    ),
    # app_id=… / 'app_key': '…'  (Adzuna sends both in the URL)
    re.compile(
        r"(?P<keep>(?<![a-z0-9])app_?(?:key|id)[\"']?\s*[=:]\s*[\"']?)[^&\s\"',}]+", re.IGNORECASE
    ),
    # https://api.telegram.org/bot<id>:<secret>/sendMessage
    re.compile(r"(?P<keep>/bot)\d+(?::|%3A)[A-Za-z0-9_-]+", re.IGNORECASE),
    # Authorization: Bearer …
    re.compile(r"(?P<keep>\bBearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE),
)

# Chatty stdlib loggers that log full request URLs (which can carry ?key=) at INFO
_QUIET_STDLIB_LOGGERS = ("httpx", "httpcore", "urllib3")


def _is_secret_field(name: str) -> bool:
    lowered = name.lower()
    if any(name in lowered for name in _SECRET_NAMES):
        return True
    return not _SECRET_SEGMENTS.isdisjoint(lowered.split("_"))


def redact_text(text: str) -> str:
    """Mask secrets embedded in free text."""
    for pattern in _TEXT_SECRET_PATTERNS:
        text = pattern.sub(rf"\g<keep>{_REDACTED}", text)
    return text


def _redact_value(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: _REDACTED if isinstance(k, str) and _is_secret_field(k) else _redact_value(v)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple)):
        return type(value)(_redact_value(v) for v in value)
    return value


def redact_secrets(_logger: Any, _method: str, event_dict: dict[str, Any]) -> dict[str, Any]:
    """structlog processor: mask secret-named fields and secrets embedded in any string value."""
    return _redact_value(event_dict)


def quiet_http_loggers() -> None:
    """Stop HTTP clients from logging request addresses."""
    for name in _QUIET_STDLIB_LOGGERS:
        logging.getLogger(name).setLevel(logging.WARNING)


def _print_from(minimum: int) -> structlog.typing.Processor:
    """Drop events below a level, after the monitoring step has counted them."""

    def drop_below(_logger: Any, method: str, event_dict: Any) -> Any:
        if structlog.stdlib.NAME_TO_LEVEL.get(event_dict.get("level", method), minimum) < minimum:
            raise structlog.DropEvent
        return event_dict

    return drop_below


def setup_logging() -> None:
    """Configure structlog. Safe to call more than once."""
    # Imported here because the monitoring package logs through this module.
    from marketforge.monitoring.capture import capture_problems

    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    processors: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.processors.add_log_level,
        structlog.processors.TimeStamper(fmt="iso"),
        structlog.processors.StackInfoRenderer(),
        # Render tracebacks to text BEFORE redaction so exception messages are scrubbed too
        structlog.processors.format_exc_info,
        redact_secrets,
        capture_problems,
        _print_from(level),
    ]
    if settings.log_format == "json":
        processors.append(structlog.processors.JSONRenderer())
    else:
        processors.append(structlog.dev.ConsoleRenderer(colors=True))

    structlog.configure(
        processors=processors,
        # Warnings always reach capture_problems, whatever LOG_LEVEL prints.
        wrapper_class=structlog.make_filtering_bound_logger(min(level, logging.WARNING)),
        context_class=dict,
        logger_factory=structlog.PrintLoggerFactory(),
        cache_logger_on_first_use=True,
    )
    quiet_http_loggers()
