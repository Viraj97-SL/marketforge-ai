"""Shared Gemini factory, response parsing and cost tracking (SPEC-001 FR-13..FR-17)."""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, LLMResult

from marketforge.config.settings import LLMSettings
from marketforge.llm.factory import make_llm, response_text
from marketforge.utils.cost_tracker import (
    CostTracker,
    CostTrackerCallback,
    price_for,
    use_cost_tracker,
)

ROOT = Path(__file__).resolve().parents[2]


class _RecordingLLM:
    """Stands in for ChatGoogleGenerativeAI and keeps its constructor arguments."""

    last_kwargs: dict[str, Any] = {}

    def __init__(self, **kwargs: Any) -> None:
        type(self).last_kwargs = kwargs


@pytest.fixture
def recorded(monkeypatch: pytest.MonkeyPatch) -> type[_RecordingLLM]:
    monkeypatch.setattr("langchain_google_genai.ChatGoogleGenerativeAI", _RecordingLLM)
    return _RecordingLLM


def _result(input_tokens: int, output_tokens: int) -> LLMResult:
    message = AIMessage(
        content="ok",
        usage_metadata={
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "total_tokens": input_tokens + output_tokens,
        },
    )
    return LLMResult(generations=[[ChatGeneration(message=message)]])


# ── Model selection ───────────────────────────────────────────────────────────


def test_default_models_are_current(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-13 / AC-13."""
    monkeypatch.delenv("FAST_MODEL", raising=False)
    monkeypatch.delenv("DEEP_MODEL", raising=False)
    llm = LLMSettings(_env_file=None)
    assert (llm.fast_model, llm.deep_model) == ("gemini-3.5-flash-lite", "gemini-3.8-flash")


def test_models_can_be_overridden_by_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-13: the rollback path."""
    monkeypatch.setenv("FAST_MODEL", "some-other-model")
    assert LLMSettings(_env_file=None).fast_model == "some-other-model"


@pytest.mark.parametrize(
    ("tier", "model"), [("fast", "gemini-3.5-flash-lite"), ("deep", "gemini-3.8-flash")]
)
def test_factory_sends_no_sampling_parameters(
    recorded: type[_RecordingLLM], tier: Any, model: str
) -> None:
    """FR-14 / AC-13: Gemini 3.x deprecates temperature, top_p and top_k."""
    make_llm(tier, agent_name="a", department="d")
    assert recorded.last_kwargs["model"] == model
    assert not {"temperature", "top_p", "top_k"} & set(recorded.last_kwargs)


def test_no_code_builds_a_gemini_client_directly() -> None:
    """FR-14 / AC-13: every call goes through the factory."""
    offenders = [
        str(path.relative_to(ROOT))
        for folder in ("src", "api", "scripts", "airflow")
        for path in (ROOT / folder).rglob("*.py")
        if path.name != "factory.py"
        and re.search(r"ChatGoogleGenerativeAI\(", path.read_text(encoding="utf-8"))
    ]
    assert offenders == []


def test_retired_sdk_is_not_a_dependency() -> None:
    """FR-17 / AC-16."""
    assert '"google-generativeai' not in (ROOT / "pyproject.toml").read_text(encoding="utf-8")


# ── Response parsing ──────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "content",
    [
        "  hello world ",
        [{"type": "text", "text": "hello world", "extras": {"signature": "x"}}],
        [{"type": "thinking", "thinking": "secret"}, {"type": "text", "text": "hello world"}],
        ["hello ", {"type": "text", "text": "world"}],
    ],
)
def test_response_text_handles_every_shape(content: Any) -> None:
    """FR-15 / AC-14: strings and block lists give the same text, without thoughts."""
    assert response_text(AIMessage(content=content)) == "hello world"


def test_skill_gate_accepts_block_list_response(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-15: a list response used to raise inside a broad except and return no skills."""
    from marketforge.nlp.taxonomy import LLMGate

    class _BlockLLM(_RecordingLLM):
        def invoke(self, _messages: Any) -> AIMessage:
            text = "```json\n" + json.dumps(["Zyxtool"]) + "\n```"
            return AIMessage(content=[{"type": "text", "text": text}])

    monkeypatch.setattr("langchain_google_genai.ChatGoogleGenerativeAI", _BlockLLM)
    gate = LLMGate()
    monkeypatch.setattr(gate._cache, "get", lambda _key: None)
    monkeypatch.setattr(gate._cache, "set", lambda _key, _value: None)
    assert gate.resolve(["Zyxtool"]) == ["Zyxtool"]


# ── Cost tracking ─────────────────────────────────────────────────────────────


def test_price_changes_on_first_of_january() -> None:
    """FR-16 / AC-15."""
    before = price_for("gemini-3.8-flash", date(2026, 12, 31))
    after = price_for("gemini-3.8-flash", date(2027, 1, 1))
    assert (before.input_per_m, before.output_per_m) == (0.75, 3.75)
    assert (after.input_per_m, after.output_per_m) == (1.50, 7.50)


def test_unknown_model_warns_and_is_not_free(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-16: an unlisted model must not look free or cheap."""
    warnings: list[str] = []
    monkeypatch.setattr(
        "marketforge.utils.cost_tracker.logger.warning", lambda event, **_kw: warnings.append(event)
    )
    assert price_for("gemini-99", date(2027, 1, 1)).output_per_m >= 7.50
    assert warnings == ["cost_tracker.unknown_model"]


def test_callback_reads_usage_metadata() -> None:
    """FR-14 / AC-15: token counts arrive on the message, not in llm_output."""
    tracker = CostTracker(run_id="r")
    CostTrackerCallback(tracker, "a", "d", "gemini-3.5-flash-lite").on_llm_end(
        _result(1_000_000, 1_000_000)
    )
    assert tracker.total_usd == pytest.approx(0.30 + 2.50)


def test_active_tracker_is_used_without_passing_it(recorded: type[_RecordingLLM]) -> None:
    """NFR-5: the module-level skill gate has no way to receive a tracker."""
    make_llm("fast", agent_name="gate3", department="nlp")
    callback = recorded.last_kwargs["callbacks"][0]
    tracker = CostTracker(run_id="r")
    callback.on_llm_end(_result(1_000_000, 0))
    assert tracker.total_usd == 0
    with use_cost_tracker(tracker):
        callback.on_llm_end(_result(1_000_000, 0))
    assert tracker.total_usd == pytest.approx(0.30)


def test_skill_gate_stops_calling_when_over_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    """NFR-5: once the cap is reached, no further paid calls are made."""
    from marketforge.nlp.taxonomy import LLMGate

    def _fail(**_kwargs: Any) -> None:
        raise AssertionError("LLM must not be built when over budget")

    monkeypatch.setattr("langchain_google_genai.ChatGoogleGenerativeAI", _fail)
    gate = LLMGate()
    monkeypatch.setattr(gate._cache, "get", lambda _key: None)
    tracker = CostTracker(run_id="r", cost_cap_usd=0.01)
    tracker.record("a", "d", "gemini-3.8-flash", 1_000_000, 0)
    with use_cost_tracker(tracker):
        assert gate.resolve(["Zyxtool"]) == []
