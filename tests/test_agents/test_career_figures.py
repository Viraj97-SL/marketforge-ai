"""The career agent states only figures it has (SPEC-007)."""

from __future__ import annotations

import asyncio
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from marketforge import llm
from marketforge.agents.graphs import user_insights as graph
from marketforge.agents.user_insights.lead_agent import UserInsightsLeadAgent
from marketforge.memory import postgres


def _prompt_for(snapshot: dict[str, Any], monkeypatch: pytest.MonkeyPatch) -> str:
    sent: list[str] = []

    class Model:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            sent.append(messages[-1].content)
            return AIMessage(content="advice")

    monkeypatch.setattr(llm, "make_llm", lambda *a, **k: Model())
    agent = UserInsightsLeadAgent()
    monkeypatch.setattr(agent, "_load_snapshot", lambda role: snapshot)
    plan = asyncio.run(agent.plan({"sanitised_profile": {"skills": "Python"}}, {}))
    asyncio.run(agent.execute(plan, {}))
    return sent[0]


def test_no_figures_when_the_database_cannot_be_read(monkeypatch: pytest.MonkeyPatch) -> None:
    def down() -> None:
        raise ConnectionError

    monkeypatch.setattr(postgres, "get_sync_engine", down)
    assert UserInsightsLeadAgent()._load_snapshot("ai_engineer") == {}


@pytest.mark.parametrize(
    "snapshot", [{}, {"top_skills": {}, "salary_p50": None, "sponsorship_rate": None}]
)
def test_missing_figures_are_called_not_available(
    snapshot: dict[str, Any], monkeypatch: pytest.MonkeyPatch
) -> None:
    prompt = _prompt_for(snapshot, monkeypatch)
    assert "Salary benchmarks: not available\n" in prompt
    assert "Sponsorship rate in UK AI market: not available\n" in prompt
    assert "£" not in prompt


def test_known_figures_are_stated(monkeypatch: pytest.MonkeyPatch) -> None:
    snapshot = {
        "top_skills": {"Python": 9},
        "salary_p25": 42_500.0,
        "salary_p50": 70_000.0,
        "salary_p75": 90_000.0,
        "salary_sample_size": 140,
        "sponsorship_rate": 0.0,
    }
    prompt = _prompt_for(snapshot, monkeypatch)
    assert "P25=£42,500 / P50=£70,000 / P75=£90,000 (n=140)" in prompt
    assert "Sponsorship rate in UK AI market: 0.0%" in prompt


@pytest.mark.parametrize("share", [None, 0.25])
def test_the_graph_states_only_figures_it_has(
    share: float | None, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[str] = []

    class Model:
        async def ainvoke(self, messages: list[Any]) -> AIMessage:
            sent.append(messages[-1].content)
            return AIMessage(content="advice")

    monkeypatch.setattr(llm, "make_llm", lambda *a, **k: Model())
    snapshot = {} if share is None else {"salary_p50": 70_000, "sponsorship_rate": share}
    state: Any = {"user_skills": ["python"], "visa_needed": True, "market_snapshot": snapshot}
    sectors = asyncio.run(graph.sector_fit(state))["sector_fit"]
    asyncio.run(graph.synthesise_narrative(state))

    if share is None:
        assert "£" not in sent[0] and "Sponsorship rate: not available\n" in sent[0]
        assert all("sponsorship_rate" not in s for s in sectors)
    else:
        assert "P50=£70,000" in sent[0] and "Sponsorship rate: 25.0%\n" in sent[0]
        assert all(s["sponsorship_rate"] == 25.0 for s in sectors)


def test_the_graph_has_no_figures_when_the_database_cannot_be_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def down() -> None:
        raise ConnectionError

    monkeypatch.setattr(postgres, "get_sync_engine", down)
    result = asyncio.run(graph.compute_gaps({"user_skills": ["python"]}))  # type: ignore[typeddict-item]
    assert result["market_snapshot"] == {}
