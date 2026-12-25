"""What a check reports, and what is known after all checks ran."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

# The numbers used by market.alert_log.severity.
Severity = Literal[1, 2, 3]
CRITICAL: Severity = 1
WARNING: Severity = 2
INFO: Severity = 3


@dataclass(frozen=True)
class Finding:
    """One problem, in words the owner can act on."""

    key: str  # "family:detail", the same for as long as the problem lasts
    severity: Severity
    message: str
    recovers: bool = True  # False for one-off events, which cannot clear
    repeats: bool = True  # False when once is enough, however long it stays true

    @property
    def family(self) -> str:
        return self.key.partition(":")[0]


@dataclass(frozen=True)
class Assessment:
    """The findings, and the families that could be judged at all."""

    findings: tuple[Finding, ...]
    judged: frozenset[str]
