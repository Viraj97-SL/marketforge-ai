"""A comparison fails on a real drop and not on noise (SPEC-007, FR-9)."""

import pytest

from evals.compare import UnusableScoresError, compare
from evals.metrics import Metric, Pair
from evals.records import Scores


def _scores(hits: int, total: int = 100, *, higher: bool = True, **changes: object) -> Scores:
    cases: dict[str, Pair] = {f"c{i:03d}": (i < hits, 1) for i in range(total)}
    metric = Metric.build(cases, dict.fromkeys(cases, "dev"), higher_is_better=higher)
    fields: dict[str, object] = {
        "source": "offline",
        "created_at": "",
        "datasets": {"skills": "x"},
        "metrics": {"m": metric},
        **changes,
    }
    return Scores.model_validate(fields)


def _status(old: Scores, new: Scores, threshold: float = 0.02) -> str:
    return compare(old, new, threshold)[0].status


def test_no_change_passes() -> None:
    assert _status(_scores(80), _scores(80)) == "same"


def test_a_clear_drop_is_a_regression() -> None:
    assert _status(_scores(80), _scores(60)) == "regression"


def test_a_small_drop_within_the_threshold_passes() -> None:
    assert _status(_scores(800, 1000), _scores(790, 1000)) == "same"


def test_a_drop_that_could_be_chance_is_inconclusive() -> None:
    assert _status(_scores(10, 12), _scores(9, 12)) == "inconclusive"


def test_a_rise_in_an_error_rate_is_a_regression() -> None:
    assert _status(_scores(10, higher=False), _scores(40, higher=False)) == "regression"
    assert _status(_scores(40, higher=False), _scores(10, higher=False)) == "better"


@pytest.mark.parametrize(
    "change",
    [{"datasets": {"skills": "y"}}, {"unanswered": 1}, {"source": "live"}, {"metrics": {}}],
)
def test_scores_that_cannot_be_compared_are_refused(change: dict[str, object]) -> None:
    with pytest.raises(UnusableScoresError):
        compare(_scores(80), _scores(80, **change), 0.02)
