"""The gates are scored through the product's own code (SPEC-007, FR-3 and FR-8)."""

import pytest

from evals.dataset import SkillCase
from evals.product import StaleRepliesError, candidate_terms, extract, skill_key
from evals.records import Call
from evals.skills import llm_calls, parse_terms, score_skills

TEXT = "Data Engineer. We use Python. You have experience with Zebracorn in London."


def _case(case_id: str = "a", text: str = TEXT) -> SkillCase:
    return SkillCase(
        id=case_id,
        split="dev",
        style="short",
        text=text,
        skills=("Python", "Zebracorn"),
        optional=(),
        non_skills=("London",),
    )


def _call(reply: str | None, prompt: str, case_id: str = "a") -> Call:
    return Call(suite="skills", case_id=case_id, model="m", prompt=prompt, reply=reply)


def _prompt(text: str = TEXT) -> str:
    return candidate_terms(text).prompt


pytestmark = pytest.mark.usefixtures("spacy_model")


def test_names_are_compared_through_the_alias_list() -> None:
    assert skill_key("Postgres") == skill_key("PostgreSQL")
    assert skill_key("REST APIs") == skill_key("rest api")
    assert skill_key("Go") != skill_key("Rust")


def test_a_saved_reply_goes_through_the_real_gate() -> None:
    result = extract(TEXT, _call('```json\n["Zebracorn"]\n```', _prompt()))
    assert result.keywords == {"python"}
    assert result.llm == {"zebracorn"}


def test_one_advert_does_not_change_the_next() -> None:
    before = extract("We use Zebracorn.", None)
    extract(TEXT, _call('["Zebracorn", "London"]', _prompt()))
    assert extract("We use Zebracorn.", None) == before


def test_a_reply_to_another_prompt_is_refused() -> None:
    with pytest.raises(StaleRepliesError):
        extract(TEXT, _call('["Zebracorn"]', "an older prompt"))


def test_the_llm_gets_credit_only_for_what_it_adds() -> None:
    scores = score_skills([_case()], {"a": _call('["Zebracorn", "London"]', _prompt())})
    assert scores["keywords.recall"].splits["all"].value == 0.5
    assert scores["all_gates.recall"].splits["all"].value == 1.0
    assert scores["llm_added.precision"].splits["all"].value == 0.5
    assert scores["all_gates.false_friends"].splits["all"].value == 1.0


def test_the_best_case_shows_what_the_llm_was_given() -> None:
    scores = score_skills([_case()], None)
    assert scores["llm_best_case.recall"].splits["all"].value == 1.0
    assert "all_gates.recall" not in scores


def test_the_shorter_name_inside_a_label_is_not_an_error() -> None:
    case = SkillCase(
        id="a",
        split="dev",
        style="short",
        text="PyTorch Zebracorn",
        skills=("PyTorch Zebracorn",),
        optional=(),
        non_skills=(),
    )
    scores = score_skills([case], None)
    assert scores["keywords.recall"].splits["all"].value == 0
    assert scores["keywords.precision"].splits["all"].value is None


@pytest.mark.parametrize("reply", ["Sure! Python", '{"skills": []}', '[{"term": "Python"}]', ""])
def test_anything_but_a_list_of_strings_is_invalid(reply: str) -> None:
    assert parse_terms(reply) is None


def test_invalid_output_is_counted_and_does_not_stop_the_run() -> None:
    scores = score_skills([_case()], {"a": _call('[{"term": "Zebracorn"}]', _prompt())})
    assert scores["llm.invalid_output"].splits["all"].value == 1.0


def test_an_unanswered_case_is_left_out_of_the_llm_scores() -> None:
    cases = [_case("a"), _case("b")]
    calls = {"a": _call('["Zebracorn"]', _prompt()), "b": _call(None, _prompt(), "b")}
    scores = score_skills(cases, calls)
    assert scores["all_gates.recall"].splits["all"].cases == 1
    assert scores["keywords.recall"].splits["all"].cases == 2


def test_only_adverts_with_unresolved_terms_need_the_llm() -> None:
    silent = _case("b", "We use Python.").model_copy(update={"skills": ("Python",)})
    assert [case.id for case in llm_calls([_case(), silent])] == ["a"]
