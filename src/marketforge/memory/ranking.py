"""Order of stored counts."""

from __future__ import annotations

from collections.abc import Mapping


def ranked(counts: Mapping[str, int] | None) -> dict[str, int]:
    """Largest first. PostgreSQL does not keep the order of keys in a JSONB column."""
    return dict(sorted((counts or {}).items(), key=lambda item: (-item[1], item[0])))
