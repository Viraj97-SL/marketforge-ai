"""Job IDs that stay the same across runs and processes."""

from __future__ import annotations

import hashlib


def stable_job_id(prefix: str, key: str) -> str:
    """
    Build a source-prefixed ID from a key such as a URL.

    Python's built-in hash() is salted per process, so an ID made with it
    changes on every worker restart and the same posting looks new each time.
    """
    return f"{prefix}_{hashlib.sha256(key.strip().encode()).hexdigest()[:16]}"
