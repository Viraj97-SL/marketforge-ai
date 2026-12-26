"""What a source must return to be kept: one advert, for a job in the UK."""

from __future__ import annotations

import re
from collections.abc import Iterable

import structlog

from marketforge.connectors.adverts import is_single_advert
from marketforge.connectors.places import is_outside_uk
from marketforge.connectors.uk_location import Place, is_uk_place
from marketforge.models.job import RawJob

logger = structlog.get_logger(__name__)

_ONLY_REMOTE = re.compile(r"(?:remote|work from home|[^\w])*", re.I)


def _is_abroad(job: RawJob) -> bool:
    """On a UK board an unknown place is in the UK. Wellfound is worldwide, so there it is not."""
    if job.source == "wellfound" and not _ONLY_REMOTE.fullmatch(job.location or ""):
        return not is_uk_place(Place(text=job.location))
    return is_outside_uk(job.location)


def uk_adverts(jobs: Iterable[RawJob]) -> list[RawJob]:
    """
    Leave out jobs abroad, and pages that are not one advert.

    This comes before anything is refreshed, so ones stored earlier leave the
    current figures too.
    """
    found = list(jobs)
    adverts = [job for job in found if is_single_advert(job.source, job.url)]
    kept = [job for job in adverts if not _is_abroad(job)]
    if len(kept) < len(found):
        logger.info(
            "data_collection.gate.rejected",
            source=found[0].source,
            not_an_advert=len(found) - len(adverts),
            outside_uk=len(adverts) - len(kept),
        )
    return kept
