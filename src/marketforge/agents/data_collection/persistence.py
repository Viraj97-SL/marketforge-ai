"""Save one collection run: refresh jobs seen again, then store the new ones."""

from __future__ import annotations

from collections.abc import Sequence
from typing import NamedTuple

import structlog

from marketforge.memory.job_records import record_sightings
from marketforge.memory.job_upkeep import tidy_jobs
from marketforge.memory.postgres import DedupStore, JobStore
from marketforge.models.job import RawJob

logger = structlog.get_logger(__name__)


class SaveResult(NamedTuple):
    refreshed: int
    saved: int
    failed: int


def save_collection(
    raw_jobs: Sequence[RawJob], new_jobs: Sequence[RawJob], run_id: str
) -> SaveResult:
    """
    Refresh `scraped_at` for every job seen this run, then insert new jobs.

    Stored rows match on job_id or dedup_hash, because rows saved before IDs
    became stable have a different ID for the same posting. A job is marked as
    seen only once it is stored, so a failed write is tried again next run.
    Last, what each source showed is recorded next to the jobs, copies of one job
    are merged and closed jobs that came back are opened again (SPEC-004).
    """
    jobs, dedup = JobStore(), DedupStore()
    refreshed = 0
    stored: set[str] = set()
    try:
        refreshed = jobs.refresh_seen(
            [j.job_id for j in raw_jobs], [j.dedup_hash for j in raw_jobs]
        )
        stored = jobs.stored_hashes([j.dedup_hash for j in raw_jobs])
        dedup.refresh_last_seen(sorted(stored))
    except Exception as exc:
        logger.error("collection.refresh_failed", error=str(exc))

    saved = failed = 0
    for job in new_jobs:
        try:
            if job.dedup_hash not in stored:
                jobs.upsert_job(job, run_id)
                saved += 1
            dedup.mark_seen(job.dedup_hash, job.job_id, job.title, job.company, job.source)
        except Exception as exc:
            failed += 1
            logger.warning("collection.write_failed", job_id=job.job_id, error=str(exc))
    logger.info("collection.saved", refreshed=refreshed, saved=saved, failed=failed)
    record_sightings(raw_jobs)
    tidy_jobs()
    return SaveResult(refreshed, saved, failed)
