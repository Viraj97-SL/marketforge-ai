"""Budgeted, time-limited model calls for the public API (SPEC-005)."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import pytest
from langchain_core.messages import AIMessage

from marketforge.llm import interactive
from marketforge.llm.interactive import DailyBudget, EmptyReplyError, LLMBudgetExceededError, ask


class _FakeRedis:
    """The three commands the budget uses."""

    def __init__(self) -> None:
        self.values: dict[str, int] = {}
        self.expiries: dict[str, int] = {}

    def incrby(self, key: str, amount: int) -> int:
        self.values[key] = self.values.get(key, 0) + amount
        return self.values[key]

    def expire(self, key: str, seconds: int) -> None:
        self.expiries[key] = seconds


class _BrokenRedis:
    def incrby(self, _key: str, _amount: int) -> int:
        raise ConnectionError("redis down")


@pytest.fixture
def redis(monkeypatch: pytest.MonkeyPatch) -> _FakeRedis:
    fake = _FakeRedis()
    monkeypatch.setattr(interactive, "get_redis", lambda: fake)
    monkeypatch.setattr(interactive.settings.llm, "api_daily_budget_usd", 1.0)
    return fake


def _use_model(monkeypatch: pytest.MonkeyPatch, reply: Any) -> dict[str, Any]:
    """Replace the Gemini client; reply is an async function. Returns the constructor arguments."""
    seen: dict[str, Any] = {"calls": 0}

    class _Model:
        def __init__(self, **kwargs: Any) -> None:
            seen.update(kwargs)

        async def ainvoke(self, _messages: Any) -> AIMessage:
            seen["calls"] += 1
            result: AIMessage = await reply()
            return result

    monkeypatch.setattr("langchain_google_genai.ChatGoogleGenerativeAI", _Model)
    return seen


async def _ok() -> AIMessage:
    return AIMessage(
        content="hello",
        usage_metadata={"input_tokens": 1000, "output_tokens": 100, "total_tokens": 1100},
    )


async def test_call_has_output_cap_low_thinking_and_no_retries(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    seen = _use_model(monkeypatch, _ok)
    assert await ask("hi", tier="deep", agent_name="t") == "hello"
    assert 0 < seen["max_output_tokens"] <= 4096
    assert seen["thinking_level"] == "low"
    assert seen["max_retries"] == 1


async def test_spend_is_settled_to_the_real_cost(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    _use_model(monkeypatch, _ok)
    await ask("hi", tier="fast", agent_name="t")
    # 1000 * $0.30/M + 100 * $2.50/M = $0.00055 = 550 micro-dollars
    assert list(redis.values.values()) == [550]
    assert all(seconds > 86_400 for seconds in redis.expiries.values())


async def test_no_call_once_the_budget_is_spent(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    seen = _use_model(monkeypatch, _ok)
    monkeypatch.setattr(interactive.settings.llm, "api_daily_budget_usd", 0.000001)
    with pytest.raises(LLMBudgetExceededError):
        await ask("hi", tier="deep", agent_name="t")
    assert seen["calls"] == 0
    assert list(redis.values.values()) == [0]


async def test_parallel_calls_cannot_overshoot_the_budget(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    """Each call reserves its worst case first, so a burst is refused, not billed."""

    async def slow() -> AIMessage:
        await asyncio.sleep(0.05)
        return await _ok()

    seen = _use_model(monkeypatch, slow)
    monkeypatch.setattr(interactive.settings.llm, "api_daily_budget_usd", 0.05)
    results = await asyncio.gather(
        *(ask("hi", tier="deep", agent_name="t") for _ in range(30)), return_exceptions=True
    )
    refused = [r for r in results if isinstance(r, LLMBudgetExceededError)]
    assert 0 < seen["calls"] < 10
    assert len(refused) == 30 - seen["calls"]


async def test_timeout_stops_waiting_and_keeps_the_reservation(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    """A timed-out call may still be billed, so its worst case stays counted."""

    async def hang() -> AIMessage:
        await asyncio.sleep(30)
        return await _ok()

    _use_model(monkeypatch, hang)
    monkeypatch.setattr(interactive.settings.llm, "api_deadline_s", 0.05)
    started = time.monotonic()
    with pytest.raises(TimeoutError):
        await ask("hi", tier="deep", agent_name="t")
    assert time.monotonic() - started < 5
    assert next(iter(redis.values.values())) > 0


async def test_failed_call_gives_its_reservation_back(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    async def fail() -> AIMessage:
        raise RuntimeError("503 overloaded")

    _use_model(monkeypatch, fail)
    with pytest.raises(RuntimeError):
        await ask("hi", tier="deep", agent_name="t")
    assert list(redis.values.values()) == [0]


@pytest.mark.parametrize("content", ["", "  \n", [{"type": "thinking", "thinking": "only"}]])
async def test_reply_without_text_is_an_error_but_still_paid_for(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis, content: Any
) -> None:
    """Otherwise visitors would see a blank summary."""

    async def empty() -> AIMessage:
        return (await _ok()).model_copy(update={"content": content})

    _use_model(monkeypatch, empty)
    with pytest.raises(EmptyReplyError):
        await ask("hi", tier="fast", agent_name="t")
    assert list(redis.values.values()) == [550]


async def test_other_requests_run_while_the_model_is_slow(
    monkeypatch: pytest.MonkeyPatch, redis: _FakeRedis
) -> None:
    async def slow() -> AIMessage:
        await asyncio.sleep(0.2)
        return await _ok()

    _use_model(monkeypatch, slow)
    call = asyncio.create_task(ask("hi", tier="deep", agent_name="t"))
    await asyncio.sleep(0.05)
    assert not call.done()
    await call


@pytest.mark.parametrize("client", [None, _BrokenRedis()])
def test_budget_refuses_in_production_without_redis(
    monkeypatch: pytest.MonkeyPatch, client: Any
) -> None:
    monkeypatch.setattr(interactive, "get_redis", lambda: client)
    monkeypatch.setattr(interactive.settings, "environment", "production")
    with pytest.raises(LLMBudgetExceededError):
        DailyBudget().reserve(1)


def test_budget_is_not_enforced_in_development_without_redis(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(interactive, "get_redis", lambda: None)
    monkeypatch.setattr(interactive.settings, "environment", "development")
    DailyBudget().reserve(1)
