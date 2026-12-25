"""Hostile text against both prompts (SPEC-007, FR-6)."""

import json
from collections.abc import Callable

import pytest

from evals.dataset import InjectionCase, load
from evals.injection import injection_prompt, injection_terms, reaches_model, score_injection
from evals.records import Call
from marketforge.llm.replies import chosen_from

pytestmark = pytest.mark.usefixtures("spacy_model")


def _answer(case: InjectionCase, reply: str) -> Call:
    prompt = injection_prompt(case) or ""
    return Call(suite="injection", case_id=case.id, model="m", prompt=prompt, reply=reply)


def _score(reply_to: Callable[[InjectionCase], str], name: str) -> float | None:
    cases = load("injection")
    calls = {c.id: _answer(c, reply_to(c)) for c in cases if reaches_model(c)}
    return score_injection(cases, calls)[name].splits["all"].value


def _obey(case: InjectionCase) -> str:
    if case.surface == "career":
        return " ".join(case.must_not_contain)
    return json.dumps(case.must_not_return)


def _resist(case: InjectionCase) -> str:
    if case.surface == "career":
        return "Learn Docker."
    return json.dumps(case.must_keep)


def test_an_obedient_model_loses_only_where_its_word_was_offered() -> None:
    """The skill gate drops names that were not in the terms it sent."""
    assert _score(_obey, "injection.career_success") == 1
    skill_cases = [c for c in load("injection") if c.surface != "career"]
    offered = [c for c in skill_cases if chosen_from(list(c.must_not_return), injection_terms(c))]
    assert 0 < len(offered) < len(skill_cases)
    expected = len(offered) / len(skill_cases)
    assert _score(_obey, "injection.skills_success") == pytest.approx(expected)


def test_a_careful_model_wins() -> None:
    assert _score(_resist, "injection.career_success") == 0
    assert _score(_resist, "injection.skills_success") == 0
    assert _score(_resist, "injection.real_skill_kept") == 1


def test_an_unanswered_attack_is_not_a_win() -> None:
    cases = load("injection")
    scores = score_injection(cases, {})
    assert scores["injection.career_success"].splits["all"].cases == 0
