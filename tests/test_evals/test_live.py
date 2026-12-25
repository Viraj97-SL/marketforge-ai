"""Live runs, with a fake model: cost cap, records and errors (SPEC-007, FR-7)."""

import json
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage

from evals import live
from evals.dataset import load
from evals.judge import RULES
from evals.score import score_run

pytestmark = pytest.mark.usefixtures("spacy_model")

ADVICE = load("saved_replies")[2].reply


class FakeModel:
    """Answers each prompt in the right shape and reports token use."""

    def __init__(self, output_tokens: int = 100, fail: Callable[[], None] | None = None) -> None:
        self.output_tokens = output_tokens
        self.fail = fail
        self.calls = 0
        self.running = 0
        self.most_running = 0
        self.lock = threading.Lock()
        self.options: list[dict[str, Any]] = []

    def __call__(self, tier: str, **options: Any) -> "FakeModel":
        self.options.append({"tier": tier, **options})
        return self

    def invoke(self, messages: list[BaseMessage]) -> AIMessage:
        with self.lock:
            self.calls += 1
            self.running += 1
            self.most_running = max(self.most_running, self.running)
        time.sleep(0.002)
        with self.lock:
            self.running -= 1
        if self.fail:
            self.fail()
        usage = {
            "input_tokens": 300,
            "output_tokens": self.output_tokens,
            "total_tokens": 300 + self.output_tokens,
        }
        return AIMessage(self._reply(str(messages[-1].content)), usage_metadata=usage)

    @staticmethod
    def _reply(prompt: str) -> str:
        if "Candidate terms:" in prompt:
            return "[]"
        if "ADVICE" in prompt:
            return json.dumps({rule: {"passed": True, "evidence": ""} for rule in RULES})
        return ADVICE


def _run(model: FakeModel, **options: Any) -> Any:
    settings = {"suites": ["skills", "career", "injection"], "split": "test", "judge": True}
    return live.run(**{**settings, "max_usd": 5.0, "concurrency": 4, **options}, factory=model)


def test_a_full_run_answers_every_planned_call_and_can_be_scored() -> None:
    model = FakeModel()
    run = _run(model)
    assert run.unanswered == 0
    assert model.calls == run.planned_calls == len(run.calls)
    assert {call.suite for call in run.calls} == {"skills", "career", "injection", "judge"}
    scores = score_run(run)
    assert scores.metrics["judge.detection"].splits["all"].value == 0
    assert scores.metrics["all_gates.recall"].splits["all"].cases == 32
    assert scores.details["usage"]["skills"]["cost_per_1000_adverts_usd"] > 0


def test_no_call_starts_when_it_could_pass_the_cap() -> None:
    model = FakeModel(output_tokens=2000)
    run = _run(model, suites=["career"], judge=False, split="all", max_usd=0.06)
    assert 0 < model.calls < run.planned_calls
    assert run.spent_usd <= 0.06
    assert run.unanswered > 0
    assert any(call.error == "cost cap reached" for call in run.calls)


def test_a_cap_too_small_for_one_call_spends_nothing() -> None:
    model = FakeModel()
    run = _run(model, max_usd=0.0001)
    assert (model.calls, run.spent_usd) == (0, 0)


def test_parallel_calls_are_limited() -> None:
    model = FakeModel()
    _run(model, concurrency=2)
    assert model.most_running <= 2


def test_an_error_is_recorded_and_its_cost_stays_counted() -> None:
    def fail() -> None:
        raise TimeoutError("slow")

    run = _run(FakeModel(fail=fail), suites=["skills"], judge=False)
    assert run.unanswered == run.planned_calls
    assert {call.error for call in run.calls} == {"TimeoutError"}
    assert run.spent_usd > 0  # it may have been billed


def test_a_rate_limit_is_tried_again_and_costs_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    class BusyError(Exception):
        code = 429

    failures = iter([True])

    def fail() -> None:
        if next(failures, False):
            raise RuntimeError("busy") from BusyError()

    waits: list[float] = []
    monkeypatch.setattr(live, "_sleep", waits.append)
    model = FakeModel(fail=fail)
    run = _run(model, suites=["skills"], judge=False, concurrency=1)
    assert run.unanswered == 0
    assert model.calls == run.planned_calls + 1
    assert len(waits) == 1


def test_a_reply_cut_off_by_the_limit_is_not_scored() -> None:
    run = _run(FakeModel(output_tokens=live.MAX_OUTPUT_TOKENS["fast"]), suites=["skills"])
    assert {call.error for call in run.calls} == {"reply reached the output limit"}


def test_each_call_has_an_output_limit_and_no_hidden_retries() -> None:
    model = FakeModel()
    _run(model)
    assert all(o["max_output_tokens"] and o["max_retries"] == 1 for o in model.options)


def test_a_run_refuses_to_start_with_tracing_on(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("langsmith.utils.tracing_is_enabled", lambda: True)
    with pytest.raises(RuntimeError, match="tracing"):
        _run(FakeModel())


def test_replies_for_other_labels_are_refused() -> None:
    run = _run(FakeModel(), suites=["skills"], judge=False)
    run.datasets["skills"] = "something else"
    with pytest.raises(RuntimeError, match="skills"):
        score_run(run)
