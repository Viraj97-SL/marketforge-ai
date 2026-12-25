"""Compare two score files case by case (SPEC-007, FR-9)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from evals.metrics import Metric, paired_difference
from evals.records import Scores

DEFAULT_THRESHOLD = 0.02
Status = Literal["regression", "inconclusive", "same", "better", "not measured"]


class UnusableScoresError(RuntimeError):
    """The two files do not measure the same thing."""


@dataclass(frozen=True)
class Difference:
    name: str
    status: Status
    old: float | None = None
    new: float | None = None
    change: float = 0.0
    low: float = 0.0
    high: float = 0.0


def _refuse_if_unusable(old: Scores, new: Scores) -> None:
    if old.source != new.source:
        raise UnusableScoresError("One file is offline and the other is live.")
    if (old.datasets, old.split) != (new.datasets, new.split):
        raise UnusableScoresError("The files used different cases.")
    if old.unanswered or new.unanswered:
        raise UnusableScoresError("A run is incomplete: some calls have no reply.")
    if missing := sorted(set(old.metrics) - set(new.metrics)):
        raise UnusableScoresError(f"Missing from the new file: {', '.join(missing)}")


def _judge(change: float, low: float, high: float, threshold: float) -> Status:
    """`change` is positive for an improvement."""
    if change < -threshold:
        return "regression" if high < 0 else "inconclusive"
    return "better" if change > threshold and low > 0 else "same"


def _compare_metric(name: str, old: Metric, new: Metric, threshold: float) -> Difference:
    shared = sorted(set(old.cases) & set(new.cases))
    before, after = [old.cases[c] for c in shared], [new.cases[c] for c in shared]
    if not sum(pair[1] for pair in before) or not sum(pair[1] for pair in after):
        return Difference(name, "not measured")
    change, low, high = paired_difference(before, after)
    if old.higher_is_better:
        status = _judge(change, low, high, threshold)
    else:
        status = _judge(-change, -high, -low, threshold)
    values = old.splits["all"].value, new.splits["all"].value
    return Difference(name, status, *values, change, low, high)


def compare(old: Scores, new: Scores, threshold: float = DEFAULT_THRESHOLD) -> list[Difference]:
    """One line per score in the old file. Raises if the files cannot be compared."""
    _refuse_if_unusable(old, new)
    return [
        _compare_metric(name, metric, new.metrics[name], threshold)
        for name, metric in old.metrics.items()
    ]


def describe(difference: Difference) -> str:
    if difference.old is None or difference.new is None:
        return f"{difference.status:<13} {difference.name}"
    return (
        f"{difference.status:<13} {difference.name:<36} "
        f"{difference.old:.3f} -> {difference.new:.3f}  "
        f"change {difference.change:+.3f} [{difference.low:+.3f}, {difference.high:+.3f}]"
    )
