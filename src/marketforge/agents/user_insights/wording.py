"""Words that career advice should not contain, because they hint at discrimination."""

from __future__ import annotations

import re

_RISKY = re.compile(r"\b(?:age|young|old|male|female|nationality|accent|religion)\b", re.I)


def risky_words(narrative: str) -> list[str]:
    """Whole words only: "leverage" and "language" are not about age."""
    return sorted({word.lower() for word in _RISKY.findall(narrative)})
