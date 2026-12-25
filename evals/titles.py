"""Score the role and seniority rules on job titles."""

from __future__ import annotations

from typing import Any

from evals.dataset import TitleCase
from evals.metrics import Metric, Pair, summarise
from marketforge.nlp.taxonomy import classify_role


def score_titles(cases: list[TitleCase]) -> tuple[dict[str, Metric], dict[str, Any]]:
    """Accuracy of both rules, plus scores per style and the mistakes in `dev`."""
    roles: dict[str, Pair] = {}
    levels: dict[str, Pair] = {}
    mistakes: list[list[str]] = []
    for case in cases:
        role, level = classify_role(case.title)
        roles[case.id] = (role in case.roles, 1)
        levels[case.id] = (level in case.levels, 1)
        if case.split == "dev" and not (roles[case.id][0] and levels[case.id][0]):
            wanted = f"{' or '.join(case.roles)}, {' or '.join(case.levels)}"
            mistakes.append([case.title, wanted, f"{role}, {level}"])
    split_of = {case.id: case.split for case in cases}
    styles = {
        style: {
            "role": summarise({c.id: roles[c.id] for c in group}).model_dump(),
            "level": summarise({c.id: levels[c.id] for c in group}).model_dump(),
        }
        for style, group in _by_style(cases).items()
    }
    metrics = {
        "titles.role": Metric.build(roles, split_of),
        "titles.level": Metric.build(levels, split_of),
    }
    return metrics, {"mistakes": mistakes, "styles": styles}


def _by_style(cases: list[TitleCase]) -> dict[str, list[TitleCase]]:
    groups: dict[str, list[TitleCase]] = {}
    for case in cases:
        groups.setdefault(case.style, []).append(case)
    return groups
