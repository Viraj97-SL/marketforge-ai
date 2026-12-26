"""Is a stored page one job advert, or a list, a profile or an article?

Three sources are read through a web search or a page of links, so they also
return pages such as "Jobs at Acme" or "What is a Data Engineer". The address
tells them apart: every site here gives its adverts an address of their own.
The same patterns are used in Python, when collecting, and in SQL, when reading.
"""

from __future__ import annotations

import re

SEARCHED_SOURCES = ("recruiter_boards", "wellfound", "specialist_boards")

# SQL LIKE patterns: % is any text and _ is one character. Checked against the
# addresses stored on 2026-12-26, except Cord and Empiric, which had no advert then.
_ADVERTS = {
    "xcede.com": ("%xcede.com/jobs/_%",),
    "harnham.com": ("%harnham.com/job/_%", "%harnham.com?p=_%", "%harnham.com/?p=_%"),
    "otta.com": ("%otta.com/jobs/_%",),
    "cord.co": ("%cord.co/u/_%/jobs/_%",),
    "empiric.co": ("%empiric.co%/job/_%", "%empiric.co%/jobs/_%"),
    "wellfound.com": ("%wellfound.com/jobs/_%", "%wellfound.com/company/_%/jobs/_%"),
    "totaljobs.com": ("%totaljobs.com/job/_%",),
    "cwjobs.co.uk": ("%cwjobs.co.uk/job/_%",),
    "cv-library.co.uk": ("%cv-library.co.uk/job/_%",),
    "jobs.theguardian.com": ("%jobs.theguardian.com/job/_%",),
}
_ADVERT_PATTERNS = tuple(p for patterns in _ADVERTS.values() for p in patterns)
_SITE_PATTERNS = tuple(f"%{site}%" for site in _ADVERTS)


def _matcher(patterns: tuple[str, ...]) -> re.Pattern[str]:
    parts = (re.escape(p).replace("%", ".*").replace("_", ".") for p in patterns)
    return re.compile("|".join(parts), re.S)


_IS_ADVERT, _IS_KNOWN_SITE = _matcher(_ADVERT_PATTERNS), _matcher(_SITE_PATTERNS)


def is_single_advert(source: str, url: str | None) -> bool:
    """False only for a page of a site we know that is not one of its adverts."""
    if source not in SEARCHED_SOURCES:
        return True
    address = url or ""
    return bool(_IS_ADVERT.fullmatch(address)) or not _IS_KNOWN_SITE.fullmatch(address)


def shown_jobs(is_sqlite: bool) -> str:
    """
    A subquery to use in place of the jobs table. Give it an alias.

    It leaves out the stored pages that are not one advert, and the copies of a
    job that is stored from a better source too, so that no list and no published
    figure counts them. Nothing is deleted.
    """
    table = "jobs" if is_sqlite else "market.jobs"
    sources = ", ".join(f"'{source}'" for source in SEARCHED_SOURCES)
    advert = " OR ".join(f"url LIKE '{pattern}'" for pattern in _ADVERT_PATTERNS)
    site = " OR ".join(f"COALESCE(url, '') LIKE '{pattern}'" for pattern in _SITE_PATTERNS)
    single = f"source NOT IN ({sources}) OR {advert} OR NOT ({site})"
    return f"(SELECT * FROM {table} WHERE merged_into IS NULL AND ({single}))"
