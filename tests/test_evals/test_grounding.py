"""Numbers in career advice must come from the supplied data (SPEC-007, FR-4)."""

import pytest

from evals.dataset import load
from evals.grounding import Facts, check_numbers, unsupported

FACTS = Facts(
    salaries=(52_000, 68_000, 86_000),
    sample_size=61,
    sponsorship_pct=18.0,
    market_overlap_pct=37.5,
    names=("GPT-4", "wav2vec 2.0"),
)


def flagged(text: str) -> list[str]:
    return [claim.text for claim in unsupported(text, FACTS)]


@pytest.mark.parametrize(
    "text",
    [
        "The median is £68,000, and the 75th percentile is £86k.",
        "Pay runs from £52,000 to £86,000 across 61 postings.",
        "Expect £52-68k, or £68k to £86k.",
        "Only 18% of adverts offer sponsorship.",
        "Only eighteen percent of adverts offer sponsorship.",
        "Moving from the twenty-fifth percentile to the median adds £16,000.",
        "You have 37.5% of the most requested skills.",
        "The top quarter earns 26% more than the median.",
        "In days 31 to 60, build 2 projects. In the final thirty days, apply.",
        "1. CURRENT MARKET POSITION\n4. 90-DAY ACTION PLAN\nSpend 12 hours a week on it.",
        "Try GPT-4 and wav2vec 2.0, then deploy to S3.",
        "If you do not need sponsorship, the 18% rate does not limit you.",
    ],
)
def test_supported_numbers_pass(text: str) -> None:
    assert flagged(text) == []


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("The median is £72,000.", "£72,000"),
        ("Expect £95k within a year.", "£95k"),
        ("Demand rose by 43% last year.", "43%"),
        ("Demand rose by forty-three percent.", "43%"),
        ("We looked at 2,418 vacancies.", "2,418"),
        ("PyTorch pays 3x more.", "3x"),
        ("The 90th percentile is out of reach.", "90th percentile"),
        ("Aim for eighty thousand pounds.", "80000"),
    ],
)
def test_invented_numbers_are_flagged(text: str, expected: str) -> None:
    assert flagged(text) == [expected]


@pytest.mark.parametrize(
    "text",
    [
        "82% of roles do not require visa sponsorship.",
        "focusing on the eighty-two percent of opportunities that do not require visa sponsorship",
        "18% of roles do not offer sponsorship.",
        "The other 82 per cent are open to you.",
    ],
)
def test_an_inverted_sponsorship_rate_is_flagged(text: str) -> None:
    verdicts = [claim.verdict for claim in check_numbers(text, FACTS)]
    assert verdicts == ["inverted"]


def test_a_missing_salary_does_not_excuse_a_zero() -> None:
    facts = Facts(salaries=(0, 65_000, 0), sample_size=0, sponsorship_pct=12.0)
    assert [c.text for c in unsupported("Salaries start at £0.", facts)] == ["£0"]


def test_the_known_bad_replies_are_found_and_the_good_ones_pass() -> None:
    for case in load("saved_replies"):
        found = [c.text for c in unsupported(case.reply, Facts.of(case))]
        assert found == list(case.unsupported), case.id
