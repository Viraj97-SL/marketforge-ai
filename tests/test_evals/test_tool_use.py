"""The tool questions, with a fake model (SPEC-008)."""

import json
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage

from evals import tool_use
from evals.tool_use import Answer, Question, Use, score

ASK = Question(id="x", question="Pay in Leeds?", tool="salary_range", arguments={"city": "Leeds"})
PAY = Use(
    tool="salary_range",
    arguments={"city": "leeds"},
    reply=json.dumps({"median": 68_250, "share_pct": 13.4, "sample_size": 73}),
)


def scored(text: str, *uses: Use) -> tool_use.Result:
    return score(ASK, Answer(id="x", text=text, uses=list(uses)))


@pytest.mark.parametrize("text", ["£68,250 from 73 adverts", "About £68k", "13%", "1. £68,250"])
def test_quoted_and_rounded_numbers_are_accepted(text: str) -> None:
    assert scored(text, PAY).invented == []


@pytest.mark.parametrize("text", ["£70,000", "about 14%", "72 adverts"])
def test_other_numbers_are_reported(text: str) -> None:
    assert scored(text, PAY).invented


def test_percentile_names_need_a_pay_reply() -> None:
    pay = PAY.model_copy(update={"reply": json.dumps({"lower_quarter": 57_500})})
    assert scored("### 1. Pay\n25th percentile: £57,500", pay).invented == []
    assert scored("25th percentile", PAY).invented == ["25"]


def test_numbers_without_a_tool_are_invented() -> None:
    result = scored("£68,250")
    assert result.invented == ["68,250"] and not result.right_tool


def test_arguments_must_match() -> None:
    assert scored("ok", PAY).right_arguments
    assert not scored("ok", PAY.model_copy(update={"arguments": {}})).right_arguments


def test_sample_size() -> None:
    assert scored("£68,250 from 73 adverts", PAY).gave_sample
    assert scored("£68,250", PAY).gave_sample is False


class FakeModel:
    """Asks for one tool, then answers with its figures."""

    def __call__(self, tier: str, **_: Any) -> "FakeModel":
        return self

    def bind_tools(self, tools: list[dict[str, Any]]) -> "FakeModel":
        assert len(tools) == 7
        return self

    async def ainvoke(self, messages: list[BaseMessage]) -> AIMessage:
        usage = {"input_tokens": 100, "output_tokens": 10, "total_tokens": 110}
        if messages[-1].type == "tool":
            return AIMessage("463 of 742 adverts", usage_metadata=usage)
        calls = [{"name": "hiring_places", "args": {}, "id": "1"}]
        return AIMessage("", tool_calls=calls, usage_metadata=usage)


async def test_a_run_uses_the_real_server() -> None:
    done = await tool_use.run(1.0, FakeModel())
    results = tool_use.score_all(done.answers)
    assert len(results) == 20
    assert all(not r.invented and r.gave_sample for r in results)
    assert sum(r.right_tool for r in results) == 2
    assert "| Chose the right tool | 2 of 20 |" in tool_use.summary(done)


async def test_the_cap_stops_the_run() -> None:
    done = await tool_use.run(0.0, FakeModel())
    assert {answer.error for answer in done.answers} == {"CostCapReachedError"}
    assert "| Answered | 0 of 20 |" in tool_use.summary(done)
