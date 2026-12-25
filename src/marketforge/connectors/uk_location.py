"""
Decide whether a posting's stated location is open to someone in the UK.

Explicit regions beat city names, because "Cambridge" may be in
Massachusetts and "London" in Ontario. Anything that cannot be placed is
rejected: this is a UK market dataset, so a missing location is not a UK one.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

_UK_COUNTRY = re.compile(
    r"\b(?:united kingdom|great britain|(?<!new )england|scotland|(?<!new south )wales|"
    r"northern ireland)\b"
    r"|\bU\.?K\b|(?-i:\bGBR?\b)",
    re.I,
)
_UK_COUNTRY_VALUES = frozenset(
    {
        "gb",
        "gbr",
        "uk",
        "united kingdom",
        "great britain",
        "england",
        "scotland",
        "wales",
        "northern ireland",
    }
)
_CITIES = (
    "london",
    "cambridge",
    "oxford",
    "manchester",
    "edinburgh",
    "glasgow",
    "bristol",
    "birmingham",
    "leeds",
    "sheffield",
    "liverpool",
    "cardiff",
    "belfast",
    "nottingham",
    "newcastle",
    "southampton",
    "brighton",
    "york",
    "exeter",
    "coventry",
    "leicester",
    "aberdeen",
    "dundee",
    "swansea",
    "milton keynes",
    "guildford",
    "warwick",
    "cheltenham",
    "slough",
    "portsmouth",
    "norwich",
)
_UK_CITY = re.compile(rf"(?<!new )(?<!east )\b(?:{'|'.join(_CITIES)}|(?-i:Reading|Bath))\b", re.I)

_STATE_CODES = (
    "AL|AK|AZ|AR|CA|CO|CT|DE|FL|GA|HI|ID|IL|IN|IA|KS|KY|LA|ME|MD|MA|MI|MN|MS|MO|MT|NE|NV|NH|NJ|"
    "NM|NY|NC|ND|OH|OK|OR|PA|RI|SC|SD|TN|TX|UT|VT|VA|WA|WV|WI|WY|DC|ON|BC|QC|AB|NS|NB|MB|SK|NSW"
)
_FOREIGN_REGIONS = (
    r"united states(?: of america)?|usa|u\.s\.a?\.?|canada(?! (?:water|square))|ontario|"
    r"australia|new south wales|new zealand|south africa|ireland|jamaica|"
    r"massachusetts|kentucky|ohio|connecticut|alabama|pennsylvania|maine|maryland|"
    r"new jersey|new hampshire|michigan|illinois|california|texas|virginia"
)
# Straight after a city name: "Cambridge, MA", "London (Ontario)", "Cambridge MA 02139".
_FOREIGN_SUFFIX = re.compile(
    rf"^[\s,(\-–]+(?:(?i:{_FOREIGN_REGIONS}|us)\b"
    rf"|(?:{_STATE_CODES})(?=\s*(?:$|[,;)/|&]|\d)))"
)
_OPEN_REMOTE = re.compile(r"\b(?:emea|europe|worldwide|global(?:ly)?|anywhere)\b", re.I)
_REMOTE = re.compile(r"\bremote\b", re.I)


class Place(NamedTuple):
    """One location as the source gives it. `country` may be a name or a code."""

    text: str
    country: str | None = None


def _names_uk_city(text: str) -> bool:
    return any(not _FOREIGN_SUFFIX.match(text[m.end() :]) for m in _UK_CITY.finditer(text))


def is_uk_place(place: Place) -> bool:
    """True when this one location is in the UK, or is remote and open to it."""
    text = place.text or ""
    if _UK_COUNTRY.search(text):
        return True
    if _REMOTE.search(text) and _OPEN_REMOTE.search(text):
        return True
    country = (place.country or "").strip().lower()
    if country:
        return country in _UK_COUNTRY_VALUES
    return _names_uk_city(text)


def uk_location(places: Iterable[Place]) -> str | None:
    """The first UK location as display text, or None when no place qualifies."""
    for place in places:
        if not is_uk_place(place):
            continue
        text = re.sub(r"\s+", " ", place.text or "").strip()
        if not text:
            return "UK"
        if _UK_COUNTRY.search(text) or _UK_CITY.search(text) or _OPEN_REMOTE.search(text):
            return text[:100]
        return f"{text[:96]}, UK"  # e.g. "Remote" with a UK country code
    return None
