"""Pay as a source gave it, and as we read it (SPEC-004 FR-10 to FR-13)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

# source_field: the source's own pay field. advert_text: read from the advert.
# estimated: the source says that it predicted the amount. unverified: we cannot tell.
PayBasis = Literal["source_field", "advert_text", "estimated", "unverified"]


@dataclass(frozen=True)
class SourcePay:
    """A source's pay fields, kept as they came. `raw` holds everything else it said about pay."""

    low: Any = None
    high: Any = None
    currency: str | None = None
    raw: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Pay:
    """Yearly pay. An end that the source did not state is None."""

    low: float | None
    high: float | None
    currency: str
    basis: PayBasis
    evidence: str | None = None  # the words around the amount, for advert_text

    @property
    def counts(self) -> bool:
        """May enter pound statistics (FR-12). Only method 2 will ask."""
        return self.currency == "GBP" and self.basis in ("source_field", "advert_text")
