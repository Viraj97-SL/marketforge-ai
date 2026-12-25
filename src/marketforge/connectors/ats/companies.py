"""
Company boards checked against the live APIs.

Every entry returned HTTP 200 on 2026-12-24, except those marked 2026-12-25,
which did so on that date. Do not add a name without checking it: 28 of the 49
names in the previous list had never existed on the platform they were listed
under, and nothing reported it.

No public board on these platforms was found for: Google DeepMind, Darktrace,
Conjecture, Featurespace. Exscientia is now part of Recursion.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

Platform = Literal["greenhouse", "lever", "ashby", "workable"]
_BOARD_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]|\.(?!\.)){0,63}")


@dataclass(frozen=True)
class Board:
    """One company's public job board."""

    platform: Platform
    name: str
    company: str
    is_startup: bool = True

    def __post_init__(self) -> None:
        if not _BOARD_NAME.fullmatch(self.name):
            raise ValueError(f"unsafe board name: {self.name!r}")

    @property
    def key(self) -> str:
        return f"{self.platform}:{self.name}"


def _gh(name: str, company: str, is_startup: bool = True) -> Board:
    return Board("greenhouse", name, company, is_startup)


def _lv(name: str, company: str, is_startup: bool = True) -> Board:
    return Board("lever", name, company, is_startup)


def _ash(name: str, company: str, is_startup: bool = True) -> Board:
    return Board("ashby", name, company, is_startup)


def _wk(name: str, company: str, is_startup: bool = True) -> Board:
    return Board("workable", name, company, is_startup)


BOARDS: tuple[Board, ...] = (
    # Greenhouse
    _gh("anthropic", "Anthropic"),
    _gh("cleo", "Cleo"),
    _gh("coreweave", "CoreWeave", False),
    _gh("databricks", "Databricks", False),
    _gh("datadog", "Datadog", False),
    _gh("deliveroo", "Deliveroo", False),
    _gh("gocardless", "GoCardless", False),
    _gh("graphcore", "Graphcore", False),
    _gh("helsing", "Helsing"),
    _gh("isomorphiclabs", "Isomorphic Labs", False),
    _gh("janestreet", "Jane Street", False),
    _gh("mangroup", "Man Group", False),
    _gh("mindfoundry", "Mind Foundry"),
    _gh("monzo", "Monzo", False),
    _gh("physicsx", "PhysicsX"),
    _gh("polyai", "PolyAI"),
    _gh("prolific", "Prolific"),
    _gh("recursionpharmaceuticals", "Recursion", False),
    _gh("scaleai", "Scale AI", False),
    _gh("stabilityai", "Stability AI"),
    _gh("waymo", "Waymo", False),
    # Lever
    _lv("apolloresearch", "Apollo Research"),
    _lv("healx", "Healx"),
    _lv("octoenergy", "Octopus Energy", False),
    _lv("palantir", "Palantir", False),
    _lv("zopa", "Zopa", False),
    # Ashby
    _ash("causaly", "Causaly"),
    _ash("cleo-2", "Cleo"),  # 2026-12-25, leadership roles; the rest are on Greenhouse
    _ash("cohere", "Cohere"),
    _ash("cuspai", "CuspAI"),
    _ash("deliveroo", "Deliveroo", False),
    _ash("elevenlabs", "ElevenLabs"),
    _ash("encord", "Encord"),
    _ash("faculty", "Faculty"),
    _ash("gradient-labs", "Gradient Labs"),
    _ash("granola", "Granola"),
    _ash("harvey", "Harvey"),
    _ash("helsing", "Helsing"),
    _ash("improbable", "Improbable"),
    _ash("incident", "incident.io"),
    _ash("ineffable", "Ineffable"),
    _ash("legora", "Legora"),
    _ash("lovable", "Lovable"),
    _ash("metaview", "Metaview"),
    _ash("motorway", "Motorway", False),
    _ash("multiverse", "Multiverse", False),
    _ash("openai", "OpenAI", False),
    _ash("oxa", "Oxa"),
    _ash("perplexity", "Perplexity"),
    _ash("poolside", "Poolside"),
    _ash("quantexa", "Quantexa", False),
    _ash("reka", "Reka"),
    _ash("seldon", "Seldon"),
    _ash("sierra", "Sierra"),
    _ash("signal-ai", "Signal AI"),
    _ash("snowflake", "Snowflake", False),
    _ash("speechmatics", "Speechmatics"),
    _ash("synthesia", "Synthesia"),
    _ash("thought-machine", "Thought Machine"),
    _ash("tractable", "Tractable"),
    _ash("v7labs.com", "V7 Labs"),
    _ash("wayve", "Wayve"),
    # Workable
    _wk("luminance-1", "Luminance"),  # 2026-12-25
)

_LEGAL_SUFFIXES = frozenset({"ltd", "limited", "plc", "inc", "llc"})
# Other names for companies listed above. Written out one by one, because
# dropping "AI" from every name would turn "Scale AI" into any company "Scale".
_OTHER_NAMES = {
    "exscientia": "recursion",
    "facultyai": "faculty",
    "poolsideai": "poolside",
    "rekaai": "reka",
}


def company_key(name: str) -> str:
    """A company name reduced for comparison: "Poly AI Ltd" and "PolyAI" match."""
    words = re.findall(r"\w+", name.casefold())
    while words and words[-1] in _LEGAL_SUFFIXES:
        words.pop()
    key = "".join(words)
    return _OTHER_NAMES.get(key, key)


def has_board(company: str, boards: Iterable[Board] = BOARDS) -> bool:
    """True when one of these boards belongs to the company, whatever its spelling."""
    return company_key(company) in {company_key(b.company) for b in boards}
