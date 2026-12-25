"""
Count the warnings and errors logged during a run.

Many places swallow an exception and only log a warning. Counting those events
puts them in the message at the end of the run.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator, Mapping, MutableMapping
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from typing import Any

_LEVELS = {"warning": 1, "warn": 1, "error": 2, "exception": 2, "critical": 3, "fatal": 3}
_NAMES = {1: "warning", 2: "error", 3: "critical"}
_NOT_IN_SAMPLE = frozenset({"event", "level", "timestamp", "exception", "stack"})
_MAX_NAME = 80
_MAX_SAMPLE = 200
_MAX_EVENTS = 200
_OTHERS = "(other events)"


@dataclass
class LogEvent:
    name: str
    level: str
    count: int
    sample: str


def _one_line(value: object, limit: int) -> str:
    return " ".join(str(value)[: limit * 2].split())[:limit]


def _sample(event: Mapping[str, Any]) -> str:
    fields = (f"{k}={_one_line(v, 100)}" for k, v in event.items() if k not in _NOT_IN_SAMPLE)
    return " ".join(fields)[:_MAX_SAMPLE]


class LogCapture:
    """Problems logged so far, one entry per event name. Safe to use from threads."""

    def __init__(self) -> None:
        self._events: dict[str, LogEvent] = {}
        self._lock = threading.Lock()

    @property
    def events(self) -> list[LogEvent]:
        with self._lock:
            return list(self._events.values())

    def add(self, rank: int, event: Mapping[str, Any]) -> None:
        name = _one_line(event.get("event", ""), _MAX_NAME)
        with self._lock:
            if name not in self._events and len(self._events) >= _MAX_EVENTS:
                name = _OTHERS
            known = self._events.get(name)
            if known is None:
                self._events[name] = LogEvent(name, _NAMES[rank], 1, _sample(event))
                return
            known.count += 1
            if rank > _LEVELS[known.level]:
                known.level = _NAMES[rank]


_current: ContextVar[LogCapture | None] = ContextVar("log_capture", default=None)
_active: list[LogCapture] = []


@contextmanager
def capture_logs() -> Iterator[LogCapture]:
    """Collect problems logged inside this block, including by its threads."""
    capture = LogCapture()
    token = _current.set(capture)
    _active.append(capture)
    try:
        yield capture
    finally:
        _active.remove(capture)
        _current.reset(token)


def capture_problems(
    _logger: Any, method: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor. Must come after the redaction step."""
    if not _active:
        return event_dict
    rank = _LEVELS.get(str(event_dict.get("level", method)))
    if rank is None:
        return event_dict
    # A plain thread does not inherit the context. Its events go to every
    # active run, because losing one is worse than counting it twice.
    current = _current.get()
    for capture in [current] if current in _active and current else list(_active):
        try:
            capture.add(rank, event_dict)
        except Exception:  # noqa: S112 - logging here would call this function again
            continue
    return event_dict
