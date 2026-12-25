"""The report is generated, never typed (SPEC-007, FR-11)."""

from pathlib import Path

import pytest

import evals
from evals.dataset import DATASETS, dataset_sha
from evals.records import Scores, read
from evals.report import NOT_RUN, render

EVALS = Path(evals.__file__).parent
LIVE = EVALS / "results" / "live.json"


@pytest.fixture(scope="module")
def offline() -> Scores:
    return read(EVALS / "results" / "offline.json", Scores)


def test_the_committed_report_matches_the_committed_results(offline: Scores) -> None:
    live = read(LIVE, Scores) if LIVE.exists() else None
    written = (EVALS.parent / "docs" / "evals" / "REPORT.md").read_text(encoding="utf-8")
    assert written == render(offline, live), "run: python -m evals report"


def test_the_committed_results_used_the_current_cases(offline: Scores) -> None:
    assert offline.datasets == {name: dataset_sha(name) for name in DATASETS}


def test_live_sections_say_not_run_yet_without_live_results(offline: Scores) -> None:
    report = render(offline, None)
    live_part = report.split("## Live results", 1)[1].split("## ", 1)[0]
    assert live_part.count(NOT_RUN) >= 10
    assert "%" not in live_part.replace("95%", "").replace("100%", "")


def test_an_incomplete_live_run_is_marked(offline: Scores) -> None:
    live = offline.model_copy(update={"source": "live", "unanswered": 3, "details": {}})
    assert "3 calls have no reply" in render(offline, live)
