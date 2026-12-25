"""The free gates must not get worse. This is the build's quality gate (SPEC-007, FR-10).

If a floor breaks, look at the change before touching evals/floors.json. Raise a
floor when the product improves; lower one only with a reason in the commit.
"""

import json
from pathlib import Path

import pytest

import evals
from evals.records import Scores
from evals.score import score_offline

FLOORS: dict[str, float] = json.loads(
    (Path(evals.__file__).parent / "floors.json").read_text(encoding="utf-8")
)


@pytest.fixture(scope="module")
def scores(spacy_model: None) -> Scores:
    return score_offline()


@pytest.mark.parametrize("name", sorted(FLOORS))
def test_score_is_at_or_above_its_floor(scores: Scores, name: str) -> None:
    metric = scores.metrics[name]
    value = metric.splits["all"].value
    assert value is not None
    if metric.higher_is_better:
        assert value >= FLOORS[name], f"{name} fell to {value:.3f}"
    else:
        assert value <= FLOORS[name], f"{name} rose to {value:.3f}"
