"""Scores and their intervals (SPEC-007, FR-2)."""

import pytest

from evals.metrics import Metric, bootstrap_interval, percentile, summarise, wilson_interval


def test_a_score_is_the_ratio_of_the_sums_over_all_cases() -> None:
    result = summarise({"a": (1, 2), "b": (3, 8)})
    assert result.value == pytest.approx(0.4)
    assert result.cases == 2


def test_the_wilson_interval_matches_published_values() -> None:
    # Newcombe (1998), table I: 81 of 263, and 0 of 20.
    assert wilson_interval(81, 263) == pytest.approx((0.2553, 0.3662), abs=1e-4)
    assert wilson_interval(0, 20) == pytest.approx((0.0, 0.1611), abs=1e-4)


def test_the_bootstrap_interval_is_close_to_theory_for_a_simple_proportion() -> None:
    low, high = bootstrap_interval([(1, 1)] * 200 + [(0, 1)] * 200)
    assert (low, high) == pytest.approx((0.451, 0.549), abs=0.01)


def test_cases_that_vary_together_widen_the_interval() -> None:
    independent = bootstrap_interval([(1, 1)] * 100 + [(0, 1)] * 100)
    clustered = bootstrap_interval([(10, 10)] * 10 + [(0, 10)] * 10)
    assert clustered[1] - clustered[0] > 2 * (independent[1] - independent[0])


def test_no_failures_in_a_few_cases_is_not_reported_as_certain() -> None:
    result = summarise({f"c{i}": (0, 1) for i in range(20)})
    assert result.value == 0
    assert result.high == pytest.approx(0.1611, abs=1e-4)


def test_nothing_to_measure_has_no_value() -> None:
    result = summarise({"a": (0, 0)})
    assert (result.value, result.low, result.high) == (None, None, None)


def test_a_metric_reports_each_split() -> None:
    metric = Metric.build({"a": (1, 1), "b": (0, 1)}, {"a": "dev", "b": "test"})
    assert metric.splits["dev"].value == 1
    assert metric.splits["test"].value == 0
    assert metric.splits["all"].value == 0.5


def test_percentiles_use_the_nearest_measured_value() -> None:
    assert percentile([5.0, 1.0, 3.0, 2.0, 4.0], 50) == 3.0
    assert percentile([float(n) for n in range(1, 101)], 95) == 95.0
    assert percentile([], 95) is None
