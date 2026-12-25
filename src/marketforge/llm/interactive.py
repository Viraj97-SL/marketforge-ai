"""
MarketForge AI — model calls made while a visitor waits.

The public API needs no login, so each call has an output limit, one overall
deadline, and a share of a daily budget that all API processes count in Redis.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from datetime import UTC, date, datetime
from typing import TYPE_CHECKING

import structlog

from marketforge.config.settings import settings
from marketforge.llm.factory import Tier, make_llm, response_text
from marketforge.memory.redis_cache import get_redis
from marketforge.utils.cost_tracker import price_for

if TYPE_CHECKING:
    from langchain_core.messages import BaseMessage

logger = structlog.get_logger(__name__)

# Includes thinking tokens. Summaries measured on 2026-12-25 used 510 to 600.
MAX_OUTPUT_TOKENS = 2048
_BUDGET_KEY_TTL_S = 2 * 86_400


class LLMBudgetExceededError(RuntimeError):
    """Today's API model budget is spent, or cannot be checked."""


class EmptyReplyError(RuntimeError):
    """The model answered without any visible text."""


@dataclass(frozen=True)
class Reservation:
    """Spend counted before a call, in millionths of a dollar."""

    key: str | None
    micro_usd: int


class DailyBudget:
    """
    Daily spend shared by every API process.

    Cost is reserved before the call, so parallel requests cannot overshoot.
    Production refuses when Redis is unavailable; development does not count.
    """

    def reserve(self, micro_usd: int) -> Reservation:
        """Count a call's worst case, or raise LLMBudgetExceededError."""
        key = f"market:llm_budget:{datetime.now(UTC).date().isoformat()}"
        cap = round(settings.llm.api_daily_budget_usd * 1_000_000)
        client = get_redis()
        if client is None:
            return self._without_redis("unavailable")
        try:
            total = int(client.incrby(key, micro_usd))
            client.expire(key, _BUDGET_KEY_TTL_S)
            if total > cap:
                client.incrby(key, -micro_usd)
        except Exception as exc:
            return self._without_redis(type(exc).__name__)
        if total > cap:
            logger.warning("llm_budget.spent", cap_usd=settings.llm.api_daily_budget_usd)
            raise LLMBudgetExceededError("daily budget spent")
        return Reservation(key, micro_usd)

    def settle(self, reservation: Reservation, actual_micro_usd: int) -> None:
        """Replace a reservation with the real cost."""
        client = get_redis()
        if reservation.key is None or client is None:
            return
        try:
            client.incrby(reservation.key, actual_micro_usd - reservation.micro_usd)
        except Exception as exc:
            # The reservation stays counted, which errs on the safe side.
            logger.warning("llm_budget.settle_failed", error=type(exc).__name__)

    @staticmethod
    def _without_redis(reason: str) -> Reservation:
        if settings.is_production:
            logger.error("llm_budget.unchecked", reason=reason)
            raise LLMBudgetExceededError("budget cannot be checked")
        return Reservation(None, 0)


def _micro_usd(model: str, input_tokens: int, output_tokens: int, on: date) -> int:
    price = price_for(model, on)
    return round(input_tokens * price.input_per_m + output_tokens * price.output_per_m)


def _actual_cost(message: BaseMessage, model: str, on: date, reserved: int) -> int:
    usage = getattr(message, "usage_metadata", None)
    if not usage:
        return reserved
    return _micro_usd(model, usage["input_tokens"], usage["output_tokens"], on)


async def ask(prompt: str, *, tier: Tier, agent_name: str) -> str:
    """
    Send one prompt and return the reply's text.

    Raises LLMBudgetExceededError before calling when the day's budget is spent,
    TimeoutError at the deadline, and EmptyReplyError when a safety block or the
    output limit leaves no text. Callers must have a fallback for all three.
    """
    from langchain_core.messages import HumanMessage

    model = settings.llm.model_for(tier)
    today = datetime.now(UTC).date()
    # A token is at least one byte, so the byte count is an upper bound.
    worst_case = _micro_usd(model, len(prompt.encode()), MAX_OUTPUT_TOKENS, today)
    budget = DailyBudget()
    reservation = await asyncio.to_thread(budget.reserve, worst_case)
    try:
        async with asyncio.timeout(settings.llm.api_deadline_s):
            llm = make_llm(
                tier,
                agent_name=agent_name,
                department="api",
                max_output_tokens=MAX_OUTPUT_TOKENS,
                thinking_level="low",
                max_retries=1,
            )
            message = await llm.ainvoke([HumanMessage(content=prompt)])
    except TimeoutError:
        raise  # It may still be billed, so the reservation stays counted.
    except Exception:
        await asyncio.to_thread(budget.settle, reservation, 0)
        raise
    cost = _actual_cost(message, model, today, worst_case)
    await asyncio.to_thread(budget.settle, reservation, cost)
    logger.info("llm_interactive.done", agent=agent_name, model=model, cost_usd=cost / 1_000_000)
    text = response_text(message)
    if not text:
        raise EmptyReplyError(f"{model} returned no text")
    return text
