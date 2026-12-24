"""
MarketForge AI — LLM Cost Tracker.

Intercepts all LangChain LLM calls, accumulates spend per run/department,
and triggers a circuit-breaker if a single run exceeds the budget cap.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

import structlog
from langchain_core.callbacks import BaseCallbackHandler

from marketforge.config.settings import settings

logger = structlog.get_logger(__name__)

_TOKENS_PER_MILLION = 1_000_000


@dataclass(frozen=True)
class Price:
    """Standard-tier USD price per million tokens, from a given date."""

    effective_from: date
    input_per_m: float
    output_per_m: float


# Newest price last. Source: https://aistudio.google.com/docs/pricing (2026-12-24)
GEMINI_PRICING: dict[str, tuple[Price, ...]] = {
    "gemini-3.5-flash-lite": (Price(date.min, 0.30, 2.50),),
    "gemini-3.8-flash": (
        Price(date.min, 0.75, 3.75),
        Price(date(2027, 1, 1), 1.50, 7.50),
    ),
}
# Used for models missing from the table: the dearest listed price, so an
# unknown model trips the cost cap early instead of looking cheap.
_UNKNOWN_MODEL_PRICE = max(
    (price for prices in GEMINI_PRICING.values() for price in prices),
    key=lambda price: price.output_per_m,
)


def price_for(model: str, on: date) -> Price:
    """Return the price in force for a model on a date."""
    prices = GEMINI_PRICING.get(model)
    if prices is None:
        logger.warning("cost_tracker.unknown_model", model=model)
        return _UNKNOWN_MODEL_PRICE
    return [price for price in prices if price.effective_from <= on][-1]


@dataclass
class CostEntry:
    agent_name:    str
    department:    str
    model:         str
    input_tokens:  int
    output_tokens: int
    cost_usd:      float


@dataclass
class CostTracker:
    """
    Thread-safe (within a single async event loop) cost accumulator.
    Injected as a LangChain callback into every LLM call.
    """
    run_id:        str
    cost_cap_usd:  float = field(default_factory=lambda: settings.llm.cost_cap_usd)

    _entries:      list[CostEntry] = field(default_factory=list, init=False)
    _total_usd:    float           = field(default=0.0, init=False)
    _tripped:      bool            = field(default=False, init=False)

    def record(self, agent_name: str, department: str, model: str,
               input_tokens: int, output_tokens: int) -> None:
        price = price_for(model, datetime.now(UTC).date())
        cost = (
            input_tokens * price.input_per_m + output_tokens * price.output_per_m
        ) / _TOKENS_PER_MILLION

        self._total_usd += cost
        self._entries.append(CostEntry(
            agent_name=agent_name, department=department, model=model,
            input_tokens=input_tokens, output_tokens=output_tokens, cost_usd=cost,
        ))

        if self._total_usd >= self.cost_cap_usd and not self._tripped:
            self._tripped = True
            logger.warning(
                "cost_tracker.circuit_breaker.tripped",
                total_usd=round(self._total_usd, 4),
                cap_usd=self.cost_cap_usd,
                run_id=self.run_id,
            )

        logger.debug(
            "cost_tracker.record",
            agent=agent_name, model=model,
            cost_usd=round(cost, 6), total_usd=round(self._total_usd, 4),
        )

    @property
    def is_over_budget(self) -> bool:
        return self._tripped

    @property
    def total_usd(self) -> float:
        return self._total_usd

    @property
    def summary(self) -> dict[str, Any]:
        by_dept: dict[str, float] = {}
        for e in self._entries:
            by_dept[e.department] = by_dept.get(e.department, 0.0) + e.cost_usd
        return {
            "run_id":       self.run_id,
            "total_usd":    round(self._total_usd, 4),
            "cap_usd":      self.cost_cap_usd,
            "tripped":      self._tripped,
            "calls":        len(self._entries),
            "by_department": {k: round(v, 4) for k, v in by_dept.items()},
        }

    def persist(self) -> None:
        """Write per-call cost entries to market.cost_log."""
        try:
            from datetime import datetime
            from sqlalchemy import text
            from marketforge.memory.postgres import get_sync_engine
            engine = get_sync_engine()
            is_sqlite = engine.dialect.name == "sqlite"
            table = "cost_log" if is_sqlite else "market.cost_log"
            now = datetime.utcnow().isoformat()
            with engine.connect() as conn:
                for e in self._entries:
                    conn.execute(text(f"""
                        INSERT INTO {table}
                            (run_id, agent_name, model, input_tokens, output_tokens, cost_usd, logged_at)
                        VALUES (:rid, :agent, :model, :it, :ot, :cost, :now)
                    """), {
                        "rid": self.run_id, "agent": e.agent_name, "model": e.model,
                        "it": e.input_tokens, "ot": e.output_tokens,
                        "cost": round(e.cost_usd, 8), "now": now,
                    })
                conn.commit()
        except Exception as exc:
            logger.warning("cost_tracker.persist.error", error=str(exc))


_active_tracker: ContextVar[CostTracker | None] = ContextVar("active_cost_tracker", default=None)


@contextmanager
def use_cost_tracker(tracker: CostTracker) -> Iterator[CostTracker]:
    """
    Charge every LLM call made inside this block to one tracker.

    Lets module-level code such as the skill-extraction gate share the run's
    budget without passing a tracker through every function.
    """
    token = _active_tracker.set(tracker)
    try:
        yield tracker
    finally:
        _active_tracker.reset(token)


def active_cost_tracker() -> CostTracker | None:
    """Return the tracker set by use_cost_tracker(), if any."""
    return _active_tracker.get()


class CostTrackerCallback(BaseCallbackHandler):
    """
    LangChain callback that records token usage into a CostTracker.
    Attached to every client by marketforge.llm.factory.make_llm().
    """

    def __init__(self, tracker: CostTracker | None, agent_name: str, department: str, model: str) -> None:
        super().__init__()
        self._tracker    = tracker
        self._agent_name = agent_name
        self._department = department
        self._model      = model

    def on_llm_end(self, response: Any, **kwargs: Any) -> None:  # type: ignore[override]
        tracker = self._tracker or _active_tracker.get()
        if tracker is None:
            return
        try:
            for generations in response.generations:
                usage = getattr(generations[0].message, "usage_metadata", None) or {}
                input_tokens = usage.get("input_tokens", 0)
                output_tokens = usage.get("output_tokens", 0)
                if input_tokens or output_tokens:
                    tracker.record(
                        self._agent_name, self._department, self._model,
                        input_tokens, output_tokens,
                    )
        except Exception as exc:
            # Telemetry must not break the pipeline, but losing it must be visible.
            logger.warning("cost_tracker.usage_unreadable", model=self._model, error=str(exc))
