"""Market figures as text for career prompts. A missing figure is never made up."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

NOT_AVAILABLE = "not available"


def salary_text(snapshot: Mapping[str, Any]) -> str:
    """The known salary percentiles, or "not available"."""
    parts = [
        f"{label}=£{int(snapshot[key]):,}"
        for label, key in (("P25", "salary_p25"), ("P50", "salary_p50"), ("P75", "salary_p75"))
        if snapshot.get(key)
    ]
    if not parts:
        return NOT_AVAILABLE
    return f"{' / '.join(parts)} (n={snapshot.get('salary_sample_size') or 'not recorded'})"


def share_text(share: float | None) -> str:
    """A share from 0 to 1 as a percentage, or "not available"."""
    return NOT_AVAILABLE if share is None else f"{round(share * 100, 1)}%"
