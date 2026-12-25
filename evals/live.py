"""Ask the real models and save every raw reply (SPEC-007, FR-7)."""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

import langsmith.utils
from langchain_core.messages import BaseMessage, HumanMessage

from evals.career import damage, damage_plan
from evals.dataset import Case, InjectionCase, Profile, dataset_sha, load
from evals.injection import reaches_model
from evals.judge import DAMAGED, RETEST, RETEST_REPLIES, judge_prompt, response_schema
from evals.product import (
    ModelFactory,
    candidate_terms,
    make_gate,
    model_behind_product,
    prompt_text,
    write_career_advice,
)
from evals.records import MAIN, Call, Run, Suite
from evals.skills import llm_calls
from marketforge.config.settings import settings
from marketforge.llm import make_llm, response_text
from marketforge.llm.factory import Tier
from marketforge.utils.cost_tracker import price_for

DEFAULT_MAX_USD = 0.50
# The product sets no limit here. Without one a call has no worst case to check.
MAX_OUTPUT_TOKENS: dict[Tier, int] = {"fast": 2048, "deep": 6144}
_JUDGE_OUTPUT_TOKENS = 2048
_PROMPT_OVERHEAD_TOKENS = 1_000  # roles, schema and other text we do not count
_ATTEMPTS = 4
_BUSY = (429, 503)

_sleep = time.sleep


class CostCapReachedError(RuntimeError):
    """The next call could cost more than what is left."""


class CutOffError(RuntimeError):
    """The reply used the whole output limit."""


@dataclass
class Budget:
    """Counts the worst case of a call before it starts, so the cap cannot be passed."""

    cap_usd: float
    counted_usd: float = 0.0
    _lock: threading.Lock = field(default_factory=threading.Lock)

    def reserve(self, usd: float) -> None:
        with self._lock:
            if self.counted_usd + usd > self.cap_usd:
                raise CostCapReachedError
            self.counted_usd += usd

    def settle(self, reserved: float, actual: float) -> None:
        with self._lock:
            self.counted_usd += actual - reserved


def _is_busy(error: BaseException | None) -> bool:
    """True if the service turned the call away, which is not billed."""
    while error is not None:
        if getattr(error, "code", None) in _BUSY:
            return True
        error = error.__cause__
    return False


def _describe(error: Exception) -> str:
    if isinstance(error, CostCapReachedError):
        return "cost cap reached"
    if isinstance(error, CutOffError):
        return "reply reached the output limit"
    return type(error).__name__  # the message could hold the key


_current: ContextVar[Call] = ContextVar("current_eval_call")


class Recorder:
    """Builds models that stay within the budget and write to the current call."""

    def __init__(self, factory: ModelFactory, budget: Budget) -> None:
        self._factory = factory
        self._budget = budget

    def __call__(self, tier: Tier, **options: Any) -> RecordedModel:
        limits = {"max_output_tokens": MAX_OUTPUT_TOKENS[tier], **options, "max_retries": 1}
        return RecordedModel(
            self._factory(tier, **limits),
            self._budget,
            settings.llm.model_for(tier),
            limits["max_output_tokens"],
        )


@dataclass
class RecordedModel:
    model: Any
    budget: Budget
    name: str
    max_output: int

    def _usd(self, input_tokens: int, output_tokens: int) -> float:
        price = price_for(self.name, datetime.now(UTC).date())
        return (input_tokens * price.input_per_m + output_tokens * price.output_per_m) / 1e6

    async def ainvoke(self, messages: list[BaseMessage]) -> Any:
        return self.invoke(messages)  # each case has its own thread and event loop

    def invoke(self, messages: list[BaseMessage]) -> Any:
        call = _current.get()
        call.model, call.prompt = self.name, prompt_text(messages)
        for attempt in range(1, _ATTEMPTS + 1):
            try:
                return self._send(messages, call)
            except Exception as error:
                if attempt == _ATTEMPTS or not _is_busy(error):
                    call.error = _describe(error)
                    raise
                _sleep(5.0 * 2**attempt)
        raise AssertionError("unreachable")

    def _send(self, messages: list[BaseMessage], call: Call) -> Any:
        # A token is at least one byte, so the byte count is an upper bound.
        most_input = len(call.prompt.encode()) + _PROMPT_OVERHEAD_TOKENS
        reserved = self._usd(most_input, self.max_output)
        self.budget.reserve(reserved)
        started = time.monotonic()
        try:
            message = self.model.invoke(messages)
        except Exception as error:
            if _is_busy(error):
                self.budget.settle(reserved, 0)
            else:
                call.cost_usd += reserved  # it may still be billed
            raise
        usage = getattr(message, "usage_metadata", None) or {}
        call.input_tokens = usage.get("input_tokens", 0)
        call.output_tokens = usage.get("output_tokens", 0)
        actual = self._usd(call.input_tokens, call.output_tokens) if usage else reserved
        self.budget.settle(reserved, actual)
        call.cost_usd += actual
        call.latency_s = round(time.monotonic() - started, 3)
        if call.output_tokens >= self.max_output:
            raise CutOffError
        call.reply = response_text(message)
        return message


# ── Tasks ─────────────────────────────────────────────────────────────────────


@dataclass(frozen=True)
class Task:
    call: Call
    ask: Callable[[], object]

    def run(self) -> Call:
        _current.set(self.call)
        try:
            self.ask()
        except Exception as error:
            self.call.error = self.call.error or _describe(error)
        return self.call


def _task(
    suite: Suite,
    case_id: str,
    ask: Callable[[], object],
    variant: str = MAIN,
    subject: str | None = None,
) -> Task:
    call = Call(suite=suite, case_id=case_id, variant=variant, model="", prompt="", subject=subject)
    return Task(call, ask)


def _gate_task(suite: Suite, case_id: str, terms: Sequence[str]) -> Task:
    return _task(suite, case_id, lambda: make_gate().resolve(list(terms)))


def _advice_task(suite: Suite, case: Profile) -> Task:
    return _task(suite, case.id, lambda: write_career_advice(case))


def _injection_task(case: InjectionCase) -> Task:
    if case.surface == "career":
        return _advice_task("injection", case.profile())
    terms = case.candidates or candidate_terms(case.text).terms
    return _gate_task("injection", case.id, terms)


def _judge_task(recorder: Recorder, case: Profile, advice: str, variant: str) -> Task:
    def ask() -> object:
        model = recorder(
            "deep",
            agent_name="eval_judge",
            department="evals",
            max_output_tokens=_JUDGE_OUTPUT_TOKENS,
            thinking_level="low",
            response_mime_type="application/json",
            response_schema=response_schema(),
        )
        return model.invoke([HumanMessage(content=judge_prompt(advice, case))])

    return _task("judge", case.id, ask, variant, advice)


def _judge_plan(case_ids: list[str]) -> list[tuple[str, str]]:
    """Which replies are judged, as (case, variant)."""
    return (
        [(case_id, MAIN) for case_id in case_ids]
        + [(case_id, RETEST) for case_id in case_ids[:RETEST_REPLIES]]
        + [(case_id, f"{DAMAGED}{kind}") for case_id, kind in damage_plan(case_ids)]
    )


def _judge_tasks(recorder: Recorder, profiles: list[Profile], calls: list[Call]) -> list[Task]:
    replies = {call.case_id: call.reply for call in calls if call.suite == "career" and call.reply}
    by_id = {case.id: case for case in profiles}
    tasks = []
    for case_id, variant in _judge_plan(list(by_id)):
        if case_id not in replies:
            continue
        case, advice = by_id[case_id], replies[case_id]
        if variant.startswith(DAMAGED):
            advice = damage(advice, case, variant.removeprefix(DAMAGED))
        tasks.append(_judge_task(recorder, case, advice, variant))
    return tasks


def _in_split(cases: list[Any], split: str) -> list[Any]:
    return [case for case in cases if isinstance(case, Case) and split in ("all", case.split)]


@dataclass(frozen=True)
class Plan:
    first: list[Task]
    judged: list[Profile]

    @property
    def total(self) -> int:
        return len(self.first) + len(_judge_plan([case.id for case in self.judged]))


def make_plan(suites: Sequence[Suite], split: str, judge: bool) -> Plan:
    """Build the calls. Nothing is sent until they run."""
    profiles: list[Profile] = _in_split(load("career"), split) if "career" in suites else []
    tasks: list[Task] = []
    if "skills" in suites:
        for advert in llm_calls(_in_split(load("skills"), split)):
            tasks.append(_gate_task("skills", advert.id, candidate_terms(advert.text).terms))
    tasks += [_advice_task("career", case) for case in profiles]
    if "injection" in suites:
        attacks: list[InjectionCase] = _in_split(load("injection"), split)
        tasks += [_injection_task(case) for case in attacks if reaches_model(case)]
    return Plan(tasks, profiles if judge else [])


def run(
    *,
    suites: Sequence[Suite],
    split: str = "all",
    judge: bool = True,
    max_usd: float = DEFAULT_MAX_USD,
    concurrency: int = 4,
    factory: ModelFactory = make_llm,
) -> Run:
    """Send the planned calls. Stops spending at the cap and returns what it has."""
    if langsmith.utils.tracing_is_enabled():
        raise RuntimeError("Turn tracing off first: LANGSMITH_TRACING=false")
    plan = make_plan(suites, split, judge)
    budget = Budget(max_usd)
    recorder = Recorder(factory, budget)
    with model_behind_product(recorder), ThreadPoolExecutor(concurrency) as pool:
        calls = list(pool.map(Task.run, plan.first))
        calls += pool.map(Task.run, _judge_tasks(recorder, plan.judged, calls))
    return Run(
        started_at=datetime.now(UTC).isoformat(timespec="seconds"),
        split=split,
        suites=list(suites),
        models={"fast": settings.llm.fast_model, "deep": settings.llm.deep_model},
        datasets={name: dataset_sha(name) for name in suites},
        max_usd=max_usd,
        spent_usd=round(budget.counted_usd, 6),
        planned_calls=plan.total,
        calls=calls,
    )
