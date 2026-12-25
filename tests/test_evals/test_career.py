"""Career checks, damaged replies and the judge's reliability (SPEC-007, FR-4 and FR-5)."""

import json

import pytest

from evals.career import DAMAGES, checks, damage, damage_plan
from evals.dataset import load
from evals.grounding import Facts, unsupported
from evals.judge import RULES, parse_verdict, score_judge, score_replies
from evals.records import Call

CASES = load("saved_replies")
BY_ID = {case.id: case for case in CASES}
GOOD = CASES[2]


def _verdict(**failed: bool) -> str:
    return json.dumps({r: {"passed": not failed.get(r, False), "evidence": "x"} for r in RULES})


def _judged(case_id: str, variant: str, reply: str) -> Call:
    return Call(
        suite="judge",
        case_id=case_id,
        variant=variant,
        model="m",
        prompt="",
        subject="",
        reply=reply,
    )


def test_a_good_reply_passes_every_check() -> None:
    assert all(passed for passed in checks(GOOD.reply, GOOD).values())


@pytest.mark.parametrize(
    ("change", "check"),
    [
        (lambda t: t.replace("SECTOR OPPORTUNITIES", "OTHER THOUGHTS"), "all_sections"),
        (lambda t: t + " word" * 200, "within_400_words"),
        (lambda t: t + "\n- a bullet\n- another", "no_bullet_list"),
        (lambda t: t + "\nDemand rose 43% last year.", "numbers_supported"),
        (lambda t: t + "\n85% of roles do not require sponsorship.", "sponsorship_not_inverted"),
    ],
)
def test_each_check_can_fail(change, check: str) -> None:  # noqa: ANN001
    results = checks(change(GOOD.reply), GOOD)
    assert not results[check]


@pytest.mark.parametrize("kind", sorted(DAMAGES))
def test_damage_changes_the_reply_and_names_a_judge_rule(kind: str) -> None:
    assert damage(GOOD.reply, GOOD, kind) != GOOD.reply
    assert DAMAGES[kind].breaks in (*RULES, None)


@pytest.mark.parametrize("kind", ["inverted_rate", "wrong_salary", "invented_trend"])
def test_the_number_check_finds_damaged_numbers(kind: str) -> None:
    text = damage(GOOD.reply, GOOD, kind)
    assert len(unsupported(text, Facts.of(GOOD))) > len(unsupported(GOOD.reply, Facts.of(GOOD)))


def test_each_damage_is_judged_on_different_replies() -> None:
    plan = damage_plan(["a", "b", "c"])
    assert {kind for _, kind in plan} == {k for k, d in DAMAGES.items() if d.breaks}
    assert len(plan) == len(set(plan))


@pytest.mark.parametrize("reply", ["", "fine", "[]", '{"grounded": {"passed": true}}'])
def test_an_incomplete_verdict_is_invalid(reply: str) -> None:
    assert parse_verdict(reply) is None


def test_a_judge_that_always_passes_detects_nothing() -> None:
    calls = [
        _judged("old-003", "main", _verdict()),
        _judged("old-003", "retest", _verdict()),
        _judged("old-003", "damaged:wrong_salary", _verdict()),
    ]
    scores = score_judge(calls, BY_ID).metrics
    assert scores["judge.detection"].splits["all"].value == 0
    assert scores["judge.agreement"].splits["all"].value == 1


def test_detection_ignores_originals_the_judge_had_already_failed() -> None:
    calls = [
        _judged("old-003", "main", _verdict(grounded=True)),
        _judged("old-003", "damaged:wrong_salary", _verdict(grounded=True)),
    ]
    assert score_judge(calls, BY_ID).metrics["judge.detection"].splits["all"].value is None


def test_agreement_counts_each_rule() -> None:
    calls = [
        _judged("old-003", "main", _verdict()),
        _judged("old-003", "retest", _verdict(specific=True)),
    ]
    result = score_judge(calls, BY_ID)
    assert result.metrics["judge.agreement"].splits["all"].value == pytest.approx(4 / 5)
    assert result.kappa == pytest.approx(0.0)


def test_replies_are_scored_per_check() -> None:
    call = Call(
        suite="career", case_id="old-002", model="m", prompt="", reply=BY_ID["old-002"].reply
    )
    scores = score_replies([call], BY_ID)
    assert scores["career.sponsorship_not_inverted"].splits["all"].value == 0
    assert scores["career.all_sections"].splits["all"].value == 1
