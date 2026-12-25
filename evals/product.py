"""Run the product's own extraction and career code with a chosen model behind it.

Nothing in src/ changes. Each helper swaps the model factory and the result
cache for the length of one block, and puts them back.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from functools import cache
from typing import Any
from unittest.mock import patch

from langchain_core.messages import AIMessage, BaseMessage

from evals.dataset import Profile, spellings
from evals.records import Call
from marketforge.agents.user_insights.lead_agent import UserInsightsLeadAgent
from marketforge.memory.redis_cache import LLMCache
from marketforge.nlp import taxonomy
from marketforge.nlp.taxonomy import LLMGate

ModelFactory = Callable[..., Any]


class StaleRepliesError(RuntimeError):
    """A saved reply answers a prompt the product no longer sends."""


class _NoCache(LLMCache):
    """Stands in for the 30-day result cache, which would hide what the model does."""

    def get(self, cache_key: str) -> None:
        return None

    def set(self, cache_key: str, value: dict[str, Any]) -> None:
        return None


def prompt_text(messages: list[BaseMessage]) -> str:
    return "\n\n".join(str(message.content) for message in messages)


class SavedModel:
    """A model that answers with one saved reply."""

    def __init__(self, call: Call) -> None:
        self.call = call
        self.stale = False

    def __call__(self, *_: Any, **__: Any) -> SavedModel:
        return self

    def invoke(self, messages: list[BaseMessage]) -> AIMessage:
        self.stale = prompt_text(messages) != self.call.prompt
        return AIMessage(self.call.reply or "")


@contextmanager
def model_behind_product(factory: ModelFactory) -> Iterator[None]:
    """Every model the product builds inside this block comes from `factory`."""
    with patch("marketforge.llm.make_llm", factory):
        yield


@contextmanager
def _untouched_taxonomy() -> Iterator[None]:
    """Forget terms learned in this block, so the order of the cases does not matter."""
    names = dict(taxonomy._taxonomy._canonical_map)
    categories = dict(taxonomy._taxonomy._category_map)
    try:
        yield
    finally:
        taxonomy._taxonomy._canonical_map = names
        taxonomy._taxonomy._category_map = categories


def make_gate() -> LLMGate:
    gate = LLMGate()
    gate._cache = _NoCache()
    return gate


# ── Skill gates ───────────────────────────────────────────────────────────────


def skill_key(name: str) -> str:
    """One spelling per skill, so labels and output can be compared."""
    plain = re.sub(r"\s+", " ", name.lower()).strip()
    return taxonomy.canonicalise(spellings_cached().get(plain, plain)).lower()


@cache
def spellings_cached() -> dict[str, str]:
    return spellings()


def keyword_keys(text: str) -> set[str]:
    return {skill_key(name) for name, _ in taxonomy._taxonomy.extract(text)}


@dataclass(frozen=True)
class Candidates:
    """What the first two gates leave for the LLM."""

    terms: tuple[str, ...]

    @property
    def sent(self) -> tuple[str, ...]:
        return self.terms[:30]  # the limit in LLMGate.resolve

    @property
    def prompt(self) -> str:
        return gate_prompt(list(self.terms))


def gate_prompt(terms: list[str]) -> str:
    """The exact prompt the third gate sends for these terms, or "" for none."""
    seen: list[str] = []

    class _Listener:
        def invoke(self, messages: list[BaseMessage]) -> AIMessage:
            seen.append(prompt_text(messages))
            return AIMessage("[]")

    with model_behind_product(lambda *_, **__: _Listener()):
        make_gate().resolve(terms)
    return seen[0] if seen else ""


class _RecordingGate:
    def __init__(self) -> None:
        self.terms: tuple[str, ...] = ()

    def resolve(self, candidate_terms: list[str]) -> list[str]:
        self.terms = tuple(candidate_terms)
        return []


def candidate_terms(text: str) -> Candidates:
    gate = _RecordingGate()
    with patch.object(taxonomy, "_llm_gate", gate), _untouched_taxonomy():
        taxonomy.extract_skills(text)
    return Candidates(gate.terms)


@dataclass(frozen=True)
class Extraction:
    """Skills found by each gate. `llm` holds only what the third gate added."""

    keywords: frozenset[str]
    spacy: frozenset[str]
    llm: frozenset[str]
    crashed: bool = False


def _keys(found: list[tuple[str, str, str, float]]) -> frozenset[str]:
    return frozenset(skill_key(name) for name, *_ in found)


def extract(text: str, call: Call | None) -> Extraction:
    """Run the gates. Without a call the third gate is off."""
    with _untouched_taxonomy():
        free = taxonomy.extract_skills(text, run_llm_gate=False)
    without_llm = Extraction(_keys(free["gate1"]), _keys(free["gate2"]), frozenset())
    if call is None:
        return without_llm
    model = SavedModel(call)
    crashed = False
    found: list[tuple[str, str, str, float]] = []
    with (
        model_behind_product(model),
        patch.object(taxonomy, "_llm_gate", make_gate()),
        _untouched_taxonomy(),
    ):
        try:
            found = taxonomy.extract_skills(text)["gate3"]
        except (TypeError, AttributeError):
            crashed = True  # the product does not check the type of each returned term
    if model.stale:
        raise StaleRepliesError(f"{call.case_id}: the prompt has changed since the run")
    added = _keys(found) - without_llm.keywords - without_llm.spacy
    return Extraction(without_llm.keywords, without_llm.spacy, added, crashed)


# ── Career advice ─────────────────────────────────────────────────────────────


def write_career_advice(profile: Profile) -> str:
    """Ask the career agent for its text. Use inside model_behind_product()."""
    agent = UserInsightsLeadAgent()
    context = {
        "sanitised_profile": {
            "skills": profile.skills,
            "target_role": profile.target_role,
            "experience_level": profile.experience_level,
        }
    }

    async def ask() -> str:
        with patch.object(agent, "_load_snapshot", lambda _: profile.snapshot.model_dump()):
            plan = await agent.plan(context, {})
        result = await agent.execute(plan, {})
        return str(result["narrative"])

    return asyncio.run(ask())
