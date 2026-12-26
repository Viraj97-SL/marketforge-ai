"""
Decide whether two names belong to the same company (SPEC-003 FR-5).

"Similar" is not "same": Cohere and Cohere Health are two companies, and so may
Scale and Scale AI be. A similar name waits for the owner.
"""

from __future__ import annotations

import re
from typing import Literal

from marketforge.connectors.ats.companies import Board, company_key

Likeness = Literal["same", "similar", "different"]

_MIN_SHARED = 4  # shorter names are part of too many others
# These follow a name without changing whose it is: "Wayve UK", "Wayve Careers".
_TAIL = re.compile(r"[\s,(|–-]+(?:uk|careers|jobs|hiring)\)?$", re.I)
_LEGAL_TAIL = re.compile(r"[\s,]+(?:ltd|limited|plc|inc|llc)\.?$", re.I)
# "luminance-1" and "cleo-2" are how some systems keep names unique.
_COUNTER = re.compile(r"[-_]\d{1,2}$")


def name_key(name: str) -> str:
    """A company name without its legal form, so that "Acme Ltd" and "ACME Limited" are equal."""
    previous = ""
    while name != previous:
        previous, name = name, _TAIL.sub("", _LEGAL_TAIL.sub("", name.strip()))
    return company_key(name)


def compare(company: str, found: str) -> Likeness:
    """How a company's name relates to a name found on a job board."""
    ours, theirs = name_key(company), name_key(found)
    if not ours or not theirs:
        return "different"
    if ours == theirs:
        return "same"
    short, long = sorted((ours, theirs), key=len)
    return "similar" if len(short) >= _MIN_SHARED and long.startswith(short) else "different"


def compare_board_name(company: str, board: Board) -> Likeness:
    """The same for a board's name in its URL, for feeds that do not name the company."""
    if board.platform == "teamtailor" and "." in board.name:  # the company's own domain
        names = board.name.split(".")[:-1]
    else:
        names = [board.name, _COUNTER.sub("", board.name)]
        if "." in board.name:  # "v7labs.com" on Ashby
            names.append(board.name.rpartition(".")[0])
    found = {compare(company, name) for name in names}
    return "same" if "same" in found else "similar" if "similar" in found else "different"
