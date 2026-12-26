"""
Company boards checked against the live APIs.

Every entry returned HTTP 200 on its `checked_on` date, from 2026-12-24 to
2026-12-26. This list is the first content of
market.company_boards, which decides what is read. Do not add a name without
checking it: 28 of the 49 names in the previous list had never existed on the
platform they were listed under, and nothing reported it.

No public board on these platforms was found for: Google DeepMind, Darktrace,
Conjecture, Featurespace. Exscientia is now part of Recursion.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import date
from typing import Literal, get_args

Platform = Literal[
    "greenhouse",
    "lever",
    "ashby",
    "workable",
    "recruitee",
    "teamtailor",
    "personio",
    "smartrecruiters",
]
_BOARD_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9_-]|\.(?!\.)){0,63}")
_DOMAIN = re.compile(r"(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}")
_FIRST_CHECK, _SPEC_003_CHECK = date(2026, 12, 24), date(2026, 12, 25)
_FINDER_CHECK = date(2026, 12, 26)


@dataclass(frozen=True)
class Board:
    """One company's public job board. On Teamtailor the name can be its own domain."""

    platform: Platform
    name: str
    company: str
    is_startup: bool = True
    checked_on: date = field(default=_FIRST_CHECK, compare=False)

    def __post_init__(self) -> None:
        if self.platform not in get_args(Platform):
            raise ValueError(f"unknown job system: {self.platform!r}")
        own_domain = self.platform == "teamtailor" and "." in self.name
        if not (_DOMAIN if own_domain else _BOARD_NAME).fullmatch(self.name):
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
    return Board("workable", name, company, is_startup, _SPEC_003_CHECK)


def _sr(name: str, company: str, is_startup: bool = True) -> Board:
    return Board("smartrecruiters", name, company, is_startup, _SPEC_003_CHECK)


def _found(platform: Platform, name: str, company: str, is_startup: bool = True) -> Board:
    return Board(platform, name, company, is_startup, _FINDER_CHECK)


# Found through the companies' own websites by the board finder on 2026-12-26.
_FOUND: tuple[Board, ...] = (
    _found("greenhouse", "bitbio", "bit.bio"),
    _found("greenhouse", "cambridgeconsultantslimited", "Cambridge Consultants", False),
    _found("greenhouse", "complyadvantage", "ComplyAdvantage", False),
    _found("greenhouse", "dexory", "Dexory"),
    _found("greenhouse", "dojo", "Dojo", False),
    _found("greenhouse", "dojouk", "Dojo", False),
    _found("greenhouse", "manygroup", "ManyPets", False),
    _found("greenhouse", "riverlane", "Riverlane"),
    _found("lever", "matillion", "Matillion", False),
    _found("ashby", "accurx", "Accurx"),
    _found("ashby", "aveni", "Aveni"),
    _found("ashby", "basecamp-research", "Basecamp Research"),
    _found("ashby", "beamery", "Beamery"),
    _found("ashby", "checkout.com", "Checkout.com", False),
    _found("ashby", "cytora.com", "Cytora"),
    _found("ashby", "datatonic", "Datatonic"),
    _found("ashby", "fractile", "Fractile"),
    _found("ashby", "fundingcircle", "Funding Circle", False),
    _found("ashby", "genomics", "Genomics"),
    _found("ashby", "harmonic-security-inc", "Harmonic Security"),
    _found("ashby", "humanoid", "Humanoid"),
    _found("ashby", "hyperexponential", "hyperexponential"),
    _found("ashby", "lumai", "Lumai"),
    _found("ashby", "marshmallow", "Marshmallow"),
    _found("ashby", "mistral.ai", "Mistral AI", False),
    _found("ashby", "oaknorth", "OakNorth", False),
    _found("ashby", "orbital", "Orbital"),
    _found("ashby", "paddle", "Paddle", False),
    _found("ashby", "permutive", "Permutive"),
    _found("ashby", "plumerai", "Plumerai"),
    _found("ashby", "Snyk", "Snyk", False),
    _found("ashby", "sophos", "Sophos", False),
    _found("ashby", "sparta-commodities", "Sparta Commodities"),
    _found("ashby", "sylvera", "Sylvera"),
    _found("ashby", "truelayer", "TrueLayer", False),
    _found("ashby", "wayflyer", "Wayflyer"),
    _found("workable", "brainomix-2", "Brainomix"),
    _found("workable", "winnow", "Winnow"),
    _found("recruitee", "adarga", "Adarga"),
    _found("recruitee", "greyparrotai", "Greyparrot"),
    _found("teamtailor", "careers.automata.tech", "Automata"),
    _found("teamtailor", "careers.satalia.com", "Satalia", False),
    _found("teamtailor", "nplan", "nPlan"),
    _found("teamtailor", "synthesized", "Synthesized"),
    # The name differs from the board's, so the owner decided (2026-12-26).
    _found("greenhouse", "tide", "Tide", False),
    _found("ashby", "bumbleinc", "Bumble", False),
    _found("ashby", "iwoca.co.uk", "iwoca", False),
    _found("ashby", "krakentech", "Kraken Technologies", False),
    _found("ashby", "relationrx", "Relation Therapeutics"),
    _found("ashby", "tesslcareers", "Tessl"),
)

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
    # Leadership roles; the rest are on Greenhouse.
    Board("ashby", "cleo-2", "Cleo", checked_on=_SPEC_003_CHECK),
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
    _wk("luminance-1", "Luminance"),
    # SmartRecruiters
    _sr("Experian", "Experian", False),
    _sr("Ubisoft2", "Ubisoft", False),
    _sr("Version1", "Version 1", False),
    _sr("Wise", "Wise", False),
    *_FOUND,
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
