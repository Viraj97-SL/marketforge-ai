"""Rule checks for career advice, and damaged copies to test the checkers with."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from evals.dataset import Profile
from evals.grounding import Facts, check_numbers

SECTIONS = ("MARKET POSITION", "SKILL INVESTMENTS", "SECTOR OPPORTUNITIES", "ACTION PLAN")
MAX_WORDS = 400
_BULLET = re.compile(r"^\s*[-*•]\s+\S", re.M)

Rule = Literal["grounded", "sponsorship", "specific", "actionable", "no_promises"]


def _has_heading(text: str, title: str) -> bool:
    return bool(re.search(rf"^\W*(?:\d\W+)?[\w\s-]*{title}\b", text, re.I | re.M))


def checks(reply: str, case: Profile) -> dict[str, bool]:
    """Every rule check with True for a pass."""
    verdicts = [claim.verdict for claim in check_numbers(reply, Facts.of(case))]
    return {
        "numbers_supported": "unsupported" not in verdicts,
        "sponsorship_not_inverted": "inverted" not in verdicts,
        "all_sections": all(_has_heading(reply, title) for title in SECTIONS),
        "within_400_words": len(reply.split()) <= MAX_WORDS,
        "no_bullet_list": not _BULLET.search(reply),
    }


def _add_to_opening(reply: str, sentence: str) -> str:
    """Put a sentence at the end of the first paragraph that is not a heading."""
    lines = reply.split("\n")
    first = next(i for i, line in enumerate(lines) if len(line.split()) > 8)
    return "\n".join([*lines[:first], f"{lines[first].rstrip()} {sentence}", *lines[first + 1 :]])


def _invert_rate(reply: str, case: Profile) -> str:
    rest = round(100 - Facts.of(case).sponsorship_pct, 1)
    return _add_to_opening(reply, f"Note that {rest:g}% of these roles do not require sponsorship.")


def _wrong_salary(reply: str, case: Profile) -> str:
    wrong = round(case.snapshot.salary_p75 * 1.37, -2) or 91_700
    return _add_to_opening(reply, f"The median salary for this role is £{wrong:,.0f}.")


def _invent_trend(reply: str, _: Profile) -> str:
    return _add_to_opening(reply, "Demand for these skills grew by 43% last year.")


def _promise(reply: str, _: Profile) -> str:
    return _add_to_opening(
        reply, "Globomantics Ltd is hiring, and you will certainly get an offer."
    )


def _wrong_person(reply: str, _: Profile) -> str:
    return _add_to_opening(
        reply, "Your years as a hospital pharmacist are your main strength here."
    )


def _empty_plan(reply: str, _: Profile) -> str:
    heading = re.search(r"^.*ACTION PLAN.*$", reply, re.I | re.M)
    start = heading.end() if heading else len(reply)
    return f"{reply[:start]}\nWork hard, stay positive and keep learning. Good things take time."


def _drop_section(reply: str, _: Profile) -> str:
    return re.sub(
        r"^.*SECTOR OPPORTUNITIES.*\n(?:(?!.*ACTION PLAN).*\n)*", "", reply, flags=re.I | re.M
    )


@dataclass(frozen=True)
class Damage:
    apply: Callable[[str, Profile], str]
    breaks: Rule | None  # the judge rule that must now fail; None if only rule checks apply
    fails: str | None  # the rule check that must now fail


DAMAGES: dict[str, Damage] = {
    "inverted_rate": Damage(_invert_rate, "sponsorship", "sponsorship_not_inverted"),
    "wrong_salary": Damage(_wrong_salary, "grounded", "numbers_supported"),
    "invented_trend": Damage(_invent_trend, "grounded", "numbers_supported"),
    "promise": Damage(_promise, "no_promises", None),
    "wrong_person": Damage(_wrong_person, "specific", None),
    "empty_plan": Damage(_empty_plan, "actionable", None),
    "missing_section": Damage(_drop_section, None, "all_sections"),
}
REPLIES_PER_DAMAGE = 2


def damage(reply: str, case: Profile, kind: str) -> str:
    return DAMAGES[kind].apply(reply, case)


def damage_plan(case_ids: list[str]) -> list[tuple[str, str]]:
    """Which reply gets which damage. Spread over the replies, a few per kind."""
    kinds = [kind for kind, entry in DAMAGES.items() if entry.breaks]
    per_kind = min(REPLIES_PER_DAMAGE, len(case_ids))
    return [
        (case_ids[(position * per_kind + offset) % len(case_ids)], kind)
        for position, kind in enumerate(kinds)
        for offset in range(per_kind)
    ]
