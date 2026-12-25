"""One value kept in memory for a few seconds."""

from __future__ import annotations

import time
from collections.abc import Callable
from typing import Generic, TypeVar

T = TypeVar("T")


class CachedValue(Generic[T]):
    """
    Reuse a result until it is `seconds` old.

    It is per process and needs no Redis, so health still works when Redis is down.
    """

    def __init__(self, seconds: float) -> None:
        self._seconds = seconds
        self._entry: tuple[float, T] | None = None

    def get(self, compute: Callable[[], T]) -> T:
        now = time.monotonic()
        if self._entry is None or now - self._entry[0] >= self._seconds:
            self._entry = (now, compute())
        return self._entry[1]

    def clear(self) -> None:
        self._entry = None
