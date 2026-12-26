"""
Types for the API's query filters: a fixed list where one exists, else a length limit.

The values used by the website are listed in tests/test_api_website_contract.py.
"""

from __future__ import annotations

from datetime import date
from typing import Annotated, Literal

from pydantic import Field

from marketforge.models.job import ExperienceLevel, RoleCategory, WorkModel

MAX_PAGE = 500
# Control characters are never part of a name, and PostgreSQL refuses some of them.
_PRINTABLE = r"^[^\x00-\x1f\x7f]*$"

# "all" and an empty value both mean "no filter".
_NoFilter = Literal["all", ""]
RoleFilter = RoleCategory | _NoFilter
LevelFilter = ExperienceLevel | _NoFilter
WorkModelFilter = WorkModel | _NoFilter
WeekFilter = date | Literal["latest"]
StatusFilter = Literal["open", "closed", "all"]

LocationFilter = Annotated[str, Field(max_length=100, pattern=_PRINTABLE)]
SourceFilter = Annotated[str, Field(max_length=50, pattern=_PRINTABLE)]
# 20 skills of up to 100 characters, with commas.
SkillListFilter = Annotated[
    str, Field(max_length=2_100, pattern=_PRINTABLE, description="Comma-separated skill names")
]
# 0 means all-time, like leaving it out.
DaysFilter = Annotated[int, Field(ge=0, le=3_650, description="Rolling window in days")]
PageFilter = Annotated[int, Field(ge=1, le=MAX_PAGE, description="Page number")]


def is_set(value: str | None) -> bool:
    """True when a filter narrows the result."""
    return value not in (None, "", "all")
