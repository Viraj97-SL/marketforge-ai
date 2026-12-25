"""SPEC-005: a model reply counts only when it has exactly the expected form."""

from __future__ import annotations

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from marketforge.agents.qa_testing.lead_agent import (
    LLMOutputValidatorAgent,
    QALeadAgent,
    ReportQualityAgent,
)
from marketforge.agents.research.lead_agent import arXivMonitorAgent
from marketforge.llm.replies import OutputEvaluation, chosen_from, parse_reply
from marketforge.nlp.taxonomy import LLMGate

CRITERIA = (
    "factual_accuracy",
    "no_superlatives_without_data",
    "reading_grade_approx_11",
    "actionability",
    "no_repetition",
    "appropriate_length_300_to_600",
    "no_hallucinated_companies",
    "positive_tone_balance",
)
REPORT = {
    "scores": dict.fromkeys(CRITERIA, 9),
    "overall": 9.0,
    "pass": True,
    "failing_criteria": [],
    "corrections": [],
}
CARD = {
    "core_technique": "Sparse attention",
    "novelty_claim": "Faster",
    "practical_applicability_score": 0.5,
    "requires_specialised_hardware": False,
    "uk_market_relevance": 0.7,
}


@pytest.fixture
def reply(monkeypatch: pytest.MonkeyPatch) -> Any:
    """Set what every model call answers. An exception is raised instead."""

    def set_reply(answer: Any) -> list[int]:
        calls: list[int] = []

        class Model:
            def __init__(self, **_kwargs: Any) -> None: ...

            def invoke(self, _messages: Any) -> AIMessage:
                calls.append(1)
                if isinstance(answer, Exception):
                    raise answer
                text = answer if isinstance(answer, str) else json.dumps(answer)
                return AIMessage(content=text)

            async def ainvoke(self, messages: Any) -> AIMessage:
                return self.invoke(messages)

        monkeypatch.setattr("langchain_google_genai.ChatGoogleGenerativeAI", Model)
        return calls

    return set_reply


# ── Reading ───────────────────────────────────────────────────────────────────


@pytest.mark.parametrize("raw", ['["a"]', ' ["a"]\n', '```json\n["a"]\n```', '```\n["a"]```'])
def test_json_with_or_without_a_fence(raw: str) -> None:
    assert parse_reply(raw, list[str]) == ["a"]


@pytest.mark.parametrize(
    "raw", ["", "a", "[1]", '{"a": 1}', "null", '["a"', 'Sure! ["a"]', '["a"] trailing']
)
def test_anything_else_is_no_reply(raw: str) -> None:
    assert parse_reply(raw, list[str]) is None


@pytest.mark.parametrize("overall", ["8", True, None, -1, 11, float("nan"), float("inf")])
def test_scores_are_numbers_in_range(overall: Any) -> None:
    assert parse_reply(json.dumps({"overall": overall}), OutputEvaluation) is None


def test_choice_keeps_the_offered_spelling() -> None:
    offered = ["Apache  Spark", "dbt", "Rust"]
    assert chosen_from(["apache spark", "DBT", "dbt"], offered) == ["Apache  Spark", "dbt"]
    assert chosen_from([], offered) == []
    assert chosen_from(["dbt", "Cobol"], offered) == ["dbt"]
    assert chosen_from(["Cobol", " "], offered) is None
    assert chosen_from(None, offered) is None


@pytest.mark.parametrize(
    ("name", "offered", "expected"),
    [
        ("AWS", "Experience with AWS", ["AWS"]),
        ("power bi", "proficiency in Power  BI", ["Power  BI"]),
        ("PyMC", "PyMC &bull", ["PyMC"]),
        ("C", "Experience with C++", None),
        ("Node", "knowledge of Node.js", None),
        ("Ray", "an array of tools", None),
        ("AWS and Zebracorn", "Experience with AWS", None),
    ],
)
def test_a_skill_inside_an_offered_phrase_counts(
    name: str, offered: str, expected: list[str] | None
) -> None:
    assert chosen_from([name], [offered]) == expected


# ── Skill gate ────────────────────────────────────────────────────────────────


@pytest.fixture
def gate(monkeypatch: pytest.MonkeyPatch) -> tuple[LLMGate, dict[str, Any]]:
    stored: dict[str, Any] = {}
    gate = LLMGate()
    monkeypatch.setattr(gate._cache, "get", stored.get)
    monkeypatch.setattr(gate._cache, "set", stored.__setitem__)
    return gate, stored


@pytest.mark.parametrize(
    "answer",
    [["Injected"], {"skills": ["dbt"]}, "dbt", ["dbt", 1], [["dbt"]], "", RuntimeError()],
)
def test_gate_discards_a_bad_reply_and_does_not_store_it(
    gate: Any, reply: Any, answer: Any
) -> None:
    calls = reply(answer)
    assert gate[0].resolve(["dbt", "Rust"]) == []
    assert gate[1] == {}
    gate[0].resolve(["dbt", "Rust"])
    assert len(calls) == 2


def test_gate_drops_only_the_terms_it_did_not_offer(gate: Any, reply: Any) -> None:
    reply(["dbt", "Injected"])
    assert gate[0].resolve(["dbt", "Rust"]) == ["dbt"]
    assert [entry["skills"] for entry in gate[1].values()] == [["dbt"]]


def test_gate_stores_a_good_reply(gate: Any, reply: Any) -> None:
    calls = reply(["dbt"])
    assert gate[0].resolve(["dbt", "Rust"]) == ["dbt"]
    assert gate[0].resolve(["dbt", "Rust"]) == ["dbt"]
    assert len(calls) == 1


def test_gate_checks_stored_replies_too(gate: Any, reply: Any) -> None:
    reply(["dbt"])
    gate[0].resolve(["dbt", "Rust"])
    [key] = gate[1]
    gate[1][key] = {"skills": ["Injected"]}
    assert gate[0].resolve(["dbt", "Rust"]) == ["dbt"]


def test_gate_accepts_only_terms_that_were_sent(gate: Any, reply: Any) -> None:
    """At most 30 are sent, so the 31st cannot be in the answer."""
    terms = [f"tool{number}" for number in range(31)]
    reply(["tool30"])
    assert gate[0].resolve(terms) == []


# ── Report and output checks ──────────────────────────────────────────────────


async def review(answer: Any, reply: Any) -> dict[str, Any]:
    reply(answer)
    agent = ReportQualityAgent()
    state: dict[str, Any] = {}
    plan = await agent.plan({"report_draft": "A report."}, state)
    try:
        result = await agent.execute(plan, state)
    except RuntimeError:
        result = {"error": "x"}  # what DeepAgent.run() passes on
    return await agent.output(result, await agent.reflect(plan, result, state))


@pytest.mark.parametrize(
    "answer",
    [
        "The report is great, pass!",
        "",
        {},
        {**REPORT, "overall": "9"},
        {**REPORT, "overall": 90},
        {**REPORT, "scores": {}},
        {"overall": 9.0},
        RuntimeError(),
    ],
)
async def test_an_unreadable_report_check_is_not_a_pass(reply: Any, answer: Any) -> None:
    result = await review(answer, reply)
    assert (result["report_passed"], result["verdict"]) == (False, "fail")
    assert result["report_score"] == 0


async def test_a_readable_report_check_decides(reply: Any) -> None:
    good = await review(REPORT, reply)
    assert (good["report_passed"], good["report_score"]) == (True, 9.0)
    bad = await review({**REPORT, "overall": 5, "corrections": ["Shorter"]}, reply)
    assert (bad["report_passed"], bad["corrections"]) == (False, ["Shorter"])


async def test_lead_agent_does_not_call_a_missing_verdict_good() -> None:
    lead = QALeadAgent()
    for result, quality in (({"report_passed": False}, "warning"), ({"error": "x"}, "warning")):
        plan = {"mode": "report_review"}
        assert (await lead.reflect(plan, result, {}))["quality"] == quality
    assert (await lead.reflect({"mode": "data_integrity"}, {}, {}))["quality"] == "good"


@pytest.mark.parametrize(
    ("answer", "rate"),
    [
        ({"overall": 9, "issues": []}, 1.0),
        ({"overall": 3, "issues": []}, 0.0),
        ({"overall": 9, "issues": ["made up"]}, 0.0),
        ({"issues": []}, 0.0),
        ("looks fine", 0.0),
        (RuntimeError(), 0.0),
    ],
)
async def test_unreadable_output_checks_count_as_failed(
    reply: Any, answer: Any, rate: float
) -> None:
    reply(answer)
    outputs = [{"agent_name": "writer", "output": "text " * 20}]
    plan = {"outputs": outputs, "sample_rate": 1.0}
    result = await LLMOutputValidatorAgent().execute(plan, {})
    assert result["validation_pass_rate"] == rate
    assert len(result["flagged_outputs"]) == (0 if rate else 1)


# ── Research cards ────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "answer",
    ["{}", {**CARD, "uk_market_relevance": 50}, {**CARD, "core_technique": "x" * 201}, [1]],
)
async def test_a_bad_paper_card_is_left_out(reply: Any, answer: Any) -> None:
    reply(answer)
    paper = {"arxiv_id": "1", "title": "T", "abstract": "A"}
    assert await arXivMonitorAgent()._generate_summary_cards([paper]) == []


async def test_a_good_paper_card_is_kept(reply: Any) -> None:
    reply(CARD)
    paper = {"arxiv_id": "1", "title": "T", "abstract": "A"}
    [card] = await arXivMonitorAgent()._generate_summary_cards([paper])
    assert card == {**CARD, "arxiv_id": "1", "title": "T"}
