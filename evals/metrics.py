"""Scores as ratios of sums, with 95% intervals (SPEC-007, FR-2).

Precision, recall, F1 and every rate are a sum of numerators over a sum of
denominators, so one interval and one comparison method serve them all.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Mapping
from typing import Literal

import numpy as np
from numpy.typing import NDArray
from pydantic import BaseModel, ConfigDict

RESAMPLES = 5_000
SEED = 7
_Z95 = 1.959964

Pair = tuple[float, float]
Split = Literal["all", "dev", "test"]
SPLITS: tuple[Split, ...] = ("all", "dev", "test")


class Estimate(BaseModel):
    """A score with its interval. All None when there was nothing to measure."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    value: float | None
    low: float | None
    high: float | None
    cases: int


def wilson_interval(successes: float, total: int) -> tuple[float, float]:
    """Interval for a proportion. Unlike the bootstrap it works at 0% and 100%."""
    share = successes / total
    spread = _Z95 * math.sqrt(share * (1 - share) / total + _Z95**2 / (4 * total**2))
    centre = share + _Z95**2 / (2 * total)
    scale = 1 + _Z95**2 / total
    return max(0.0, (centre - spread) / scale), min(1.0, (centre + spread) / scale)


def _resampled_sums(columns: NDArray[np.float64]) -> NDArray[np.float64]:
    """Column sums for each resample of the rows. Rows are cases."""
    rng = np.random.default_rng(SEED)
    rows = len(columns)
    picks = rng.integers(0, rows, size=(RESAMPLES, rows))
    sums: NDArray[np.float64] = columns[picks].sum(axis=1)
    return sums


def _ratio(top: NDArray[np.float64], bottom: NDArray[np.float64]) -> NDArray[np.float64]:
    return np.divide(top, bottom, out=np.full_like(top, np.nan), where=bottom > 0)


def _middle_95(values: NDArray[np.float64]) -> tuple[float, float]:
    low, high = np.nanpercentile(values, [2.5, 97.5])
    return float(low), float(high)


def bootstrap_interval(pairs: Iterable[Pair]) -> tuple[float, float]:
    """Interval of a ratio of sums, resampling whole cases."""
    sums = _resampled_sums(np.array(list(pairs), dtype=np.float64))
    return _middle_95(_ratio(sums[:, 0], sums[:, 1]))


def paired_difference(old: list[Pair], new: list[Pair]) -> tuple[float, float, float]:
    """New score minus old on the same cases, with its interval."""
    columns = np.hstack([np.array(old, dtype=np.float64), np.array(new, dtype=np.float64)])
    total = columns.sum(axis=0)
    sums = _resampled_sums(columns)
    differences = _ratio(sums[:, 2], sums[:, 3]) - _ratio(sums[:, 0], sums[:, 1])
    return float(total[2] / total[3] - total[0] / total[1]), *_middle_95(differences)


def summarise(cases: Mapping[str, Pair]) -> Estimate:
    top = sum(pair[0] for pair in cases.values())
    bottom = sum(pair[1] for pair in cases.values())
    if not bottom:
        return Estimate(value=None, low=None, high=None, cases=len(cases))
    if top in (0, bottom):
        # Every resample would give the same score, which looks like certainty.
        counted = sum(pair[1] > 0 for pair in cases.values())
        low, high = wilson_interval(counted if top else 0, counted)
    else:
        low, high = bootstrap_interval(cases.values())
    return Estimate(value=top / bottom, low=low, high=high, cases=len(cases))


class Metric(BaseModel):
    """One score per split, and the counts per case that a comparison needs."""

    model_config = ConfigDict(extra="forbid")

    higher_is_better: bool
    splits: dict[Split, Estimate]
    cases: dict[str, Pair]

    @classmethod
    def build(
        cls, cases: dict[str, Pair], split_of: Mapping[str, str], *, higher_is_better: bool = True
    ) -> Metric:
        chosen = {
            split: {k: v for k, v in cases.items() if split in ("all", split_of[k])}
            for split in SPLITS
        }
        return cls(
            higher_is_better=higher_is_better,
            splits={split: summarise(part) for split, part in chosen.items()},
            cases=cases,
        )


def percentile(values: list[float], percent: float) -> float | None:
    """Nearest-rank percentile, so the answer is always a measured value."""
    if not values:
        return None
    rank = max(1, math.ceil(percent / 100 * len(values)))
    return sorted(values)[rank - 1]
