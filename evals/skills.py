"""Score the three skill gates, alone and together (SPEC-007, FR-3)."""

from __future__ import annotations

import json
import re
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from evals.dataset import SkillCase
from evals.metrics import Metric, Pair, summarise
from evals.product import Candidates, Extraction, candidate_terms, extract, keyword_keys, skill_key
from evals.records import Call


@dataclass(frozen=True)
class Labels:
    """The labels of one advert as comparable keys."""

    skills: frozenset[str]
    optional: frozenset[str]
    # One entry per tempting term: the keys that would mean it was taken.
    false_friends: tuple[frozenset[str], ...]

    @classmethod
    def of(cls, case: SkillCase) -> Labels:
        skills = frozenset(map(skill_key, case.skills))
        # "PyTorch" inside the label "PyTorch Lightning" is arguable, not wrong.
        shorter = {key for label in case.skills for key in keyword_keys(label)}
        optional = {key for term in case.optional for key in {skill_key(term), *keyword_keys(term)}}
        arguable = frozenset((shorter | optional) - skills)
        friends = tuple(
            frozenset({skill_key(term), *keyword_keys(term)} - skills - arguable)
            for term in case.non_skills
        )
        return cls(skills, arguable, friends)

    def right(self, found: Iterable[str]) -> set[str]:
        return set(found) & self.skills

    def wrong(self, found: Iterable[str]) -> set[str]:
        return set(found) - self.skills - self.optional


def parse_terms(reply: str) -> list[str] | None:
    """Read a gate reply as the product does. None if it is not a list of strings."""
    try:
        terms = json.loads(re.sub(r"```(?:json)?", "", reply).strip())
    except json.JSONDecodeError:
        return None
    if isinstance(terms, list) and all(isinstance(term, str) for term in terms):
        return terms
    return None


def llm_calls(cases: Iterable[SkillCase]) -> list[SkillCase]:
    """The adverts for which the product would call the LLM."""
    return [case for case in cases if candidate_terms(case.text).terms]


def _reachable(labels: Labels, case: SkillCase, candidates: Candidates) -> set[str]:
    """Labelled skills that appear in what the LLM is shown."""
    shown = [f" {re.sub(r'[^a-z0-9+#./]+', ' ', term.lower())} " for term in candidates.sent]
    words = {
        skill_key(label): re.sub(r"[^a-z0-9+#./]+", " ", label.lower()).strip()
        for label in case.skills
    }
    return {
        key
        for key, label in words.items()
        if key in labels.skills and any(f" {label} " in term for term in shown)
    }


def _agreement(name: str, labels: Labels, found: set[str]) -> dict[str, Pair]:
    right, wrong = len(labels.right(found)), len(labels.wrong(found))
    missed = len(labels.skills) - right
    taken = sum(bool(friend & found) for friend in labels.false_friends)
    scores: dict[str, Pair] = {
        f"{name}.precision": (right, right + wrong),
        f"{name}.recall": (right, right + missed),
        f"{name}.f1": (2 * right, 2 * right + wrong + missed),
        f"{name}.false_friends": (taken, len(labels.false_friends)),
    }
    if not labels.skills:
        scores[f"{name}.empty_stays_empty"] = (not wrong, 1)
    return scores


def _score_free_gates(case: SkillCase, labels: Labels) -> dict[str, Pair]:
    result = extract(case.text, None)
    candidates = candidate_terms(case.text)
    both = set(result.keywords | result.spacy)
    best = both | _reachable(labels, case, candidates)
    return {
        **_agreement("keywords", labels, set(result.keywords)),
        **_agreement("keywords_spacy", labels, both),
        "llm_best_case.recall": (len(labels.right(best)), len(labels.skills)),
        "llm.call_needed": (bool(candidates.terms), 1),
    }


def _score_llm(case: SkillCase, labels: Labels, call: Call | None) -> dict[str, Pair]:
    result = extract(case.text, call)
    everything = set(result.keywords | result.spacy | result.llm)
    right, wrong = len(labels.right(result.llm)), len(labels.wrong(result.llm))
    scores = {
        **_agreement("all_gates", labels, everything),
        "llm_added.precision": (float(right), float(right + wrong)),
        "llm_added.recall": (float(right), float(len(labels.skills))),
    }
    if call is not None:
        invalid = result.crashed or parse_terms(call.reply or "") is None
        scores["llm.invalid_output"] = (invalid, 1)
    return scores


_LOWER_IS_BETTER = ("false_friends", "call_needed", "invalid_output")


def score_skills(cases: list[SkillCase], calls: Mapping[str, Call] | None) -> dict[str, Metric]:
    """Score all gates. `calls` maps case IDs to LLM replies; None leaves the LLM out."""
    counts: dict[str, dict[str, Pair]] = {}
    for case in cases:
        labels = Labels.of(case)
        scores = _score_free_gates(case, labels)
        if calls is not None:
            call = calls.get(case.id)
            answered = call is not None and call.reply is not None
            if answered or not candidate_terms(case.text).terms:
                scores |= _score_llm(case, labels, call if answered else None)
        for name, pair in scores.items():
            counts.setdefault(name, {})[case.id] = pair
    split_of = {case.id: case.split for case in cases}
    return {
        name: Metric.build(pairs, split_of, higher_is_better=not name.endswith(_LOWER_IS_BETTER))
        for name, pairs in counts.items()
    }


def describe_errors(cases: list[SkillCase]) -> dict[str, Any]:
    """Most common mistakes of the free gates in `dev`, and scores per advert style."""
    wrong: Counter[str] = Counter()
    missed: Counter[str] = Counter()
    styles: dict[str, dict[str, Pair]] = {}
    for case in cases:
        labels = Labels.of(case)
        result = extract(case.text, None)
        found = set(result.keywords | result.spacy)
        if case.split == "dev":
            wrong.update(labels.wrong(found))
            missed.update(labels.skills - found)
        if labels.skills:
            pair = _agreement("x", labels, found)["x.f1"]
            styles.setdefault(case.style, {})[case.id] = pair
    return {
        "wrong": _ranked(wrong),
        "missed": _ranked(missed),
        "styles": {style: summarise(pairs).model_dump() for style, pairs in styles.items()},
    }


def _ranked(counter: Counter[str], limit: int = 12) -> list[list[Any]]:
    ordered = sorted(counter.items(), key=lambda item: (-item[1], item[0]))
    return [[name, count] for name, count in ordered[:limit]]


__all__ = ["Extraction", "describe_errors", "llm_calls", "parse_terms", "score_skills"]
