"""
Which source showed which job, when, and what it said (SPEC-004 FR-1 to FR-3, FR-10).

Written next to the job rows after each collection run. Nothing published reads
these tables yet, and a failure here is logged but never stops collection.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import asdict, dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

import structlog
from sqlalchemy import bindparam, text
from sqlalchemy.engine import Connection

from marketforge.memory import postgres
from marketforge.models.job import RawJob
from marketforge.models.pay import SourcePay
from marketforge.nlp.pay import job_pay, stored_basis

logger = structlog.get_logger(__name__)

_CHUNK = 300  # jobs per transaction
_PAY = (
    "raw_pay",
    "salary_min",
    "salary_max",
    "salary_currency",
    "salary_basis",
    "salary_evidence",
)
SOURCE_COLUMNS = (
    "job_id",
    "source",
    "source_job_id",
    "url",
    "title",
    "company",
    "location",
    "description",
    "posted_date",
    *_PAY,
    "first_seen_at",
    "first_seen_basis",
    "last_seen_at",
    "recorded_by",
)
WEEK_COLUMNS = ("job_id", "source", "week_start", "first_seen_at", "last_seen_at", "recorded_by")

Row = dict[str, Any]


@dataclass
class RecordResult:
    recorded: Counter[str] = field(default_factory=Counter)  # source -> jobs
    unmatched: Counter[str] = field(default_factory=Counter)  # source -> postings we do not store
    failed: int = 0


def week_of(moment: date) -> date:
    """The Monday of the week."""
    return moment - timedelta(days=moment.weekday())


def raw_pay_json(stated: SourcePay | None) -> str | None:
    """The source's own pay fields as JSON, or None when it gave none."""
    if stated is None:
        return None
    given = {k: v for k, v in asdict(stated).items() if v not in (None, {})}
    flags = [v for v in stated.raw.values() if v is not None]
    return json.dumps(given, default=str) if flags or {"low", "high"} & given.keys() else None


def insert_sql(table: str, columns: Sequence[str]) -> str:
    values = ", ".join(f":{c}" for c in columns)
    return f"INSERT INTO {table} ({', '.join(columns)}) VALUES ({values})"


class JobRecordStore:
    def __init__(self) -> None:
        self._engine = postgres.get_sync_engine()
        self.is_sqlite = self._engine.dialect.name == "sqlite"
        prefix = "" if self.is_sqlite else "market."
        self._jobs = f"{prefix}jobs"
        self._upsert_source = self._source_sql(f"{prefix}job_sources")
        self._upsert_week = self._week_sql(f"{prefix}job_weeks")

    @staticmethod
    def _source_sql(table: str) -> str:
        """
        The latest sighting wins, but an empty value never replaces a known one.

        Pay is replaced as a whole, so one sighting's minimum is never joined to
        another one's maximum. The first-seen time never changes.
        """
        said_pay = "EXCLUDED.raw_pay IS NOT NULL OR EXCLUDED.salary_basis IS NOT NULL"
        pay = ", ".join(
            f"{c} = CASE WHEN {said_pay} THEN EXCLUDED.{c} ELSE {table}.{c} END" for c in _PAY
        )
        return f"""
            {insert_sql(table, SOURCE_COLUMNS)}
            ON CONFLICT (job_id, source, source_job_id) DO UPDATE SET
                url = COALESCE(EXCLUDED.url, {table}.url),
                title = EXCLUDED.title,
                company = EXCLUDED.company,
                location = EXCLUDED.location,
                description = COALESCE({table}.description, EXCLUDED.description),
                posted_date = COALESCE(EXCLUDED.posted_date, {table}.posted_date),
                {pay},
                last_seen_at = EXCLUDED.last_seen_at,
                recorded_by = EXCLUDED.recorded_by
        """

    @staticmethod
    def _week_sql(table: str) -> str:
        return f"""
            {insert_sql(table, WEEK_COLUMNS)}
            ON CONFLICT (job_id, source, week_start) DO UPDATE SET
                last_seen_at = EXCLUDED.last_seen_at,
                recorded_by = EXCLUDED.recorded_by
        """

    def stamp(self, moment: datetime) -> str:
        """A UTC time. SQLite compares text, so it keeps the form the other tables use."""
        plain = moment.astimezone(UTC).replace(tzinfo=None) if moment.tzinfo else moment
        return plain.isoformat() + ("" if self.is_sqlite else "+00:00")

    def record(self, raw_jobs: Sequence[RawJob]) -> RecordResult:
        """Record every posting that belongs to a stored job, in small transactions."""
        result = RecordResult()
        for start in range(0, len(raw_jobs), _CHUNK):
            chunk = raw_jobs[start : start + _CHUNK]
            try:
                with self._engine.begin() as conn:
                    recorded, unmatched = self._record_chunk(conn, chunk)
            except Exception as exc:
                result.failed += len(chunk)
                logger.error("job_records.write_failed", jobs=len(chunk), error=type(exc).__name__)
                continue
            result.recorded += recorded
            result.unmatched += unmatched
        return result

    def _record_chunk(
        self, conn: Connection, chunk: Sequence[RawJob]
    ) -> tuple[Counter[str], Counter[str]]:
        sources: dict[tuple[str, str, str], Row] = {}
        weeks: dict[tuple[str, str, str], Row] = {}
        unmatched: Counter[str] = Counter()
        for posting, stored_jobs in self._matches(conn, chunk):
            if not stored_jobs:
                unmatched[posting.source] += 1
            for stored in stored_jobs:
                row = self._source_row(posting, stored)
                week = self._week_row(row, posting)
                sources[(row["job_id"], row["source"], row["source_job_id"])] = row
                weeks[(week["job_id"], week["source"], week["week_start"])] = week
                self._confirm_pay(conn, posting, stored, row["salary_basis"])
        if sources:
            conn.execute(text(self._upsert_source), list(sources.values()))
            conn.execute(text(self._upsert_week), list(weeks.values()))
        return Counter(source for _, source, _ in sources), unmatched

    def _matches(
        self, conn: Connection, chunk: Sequence[RawJob]
    ) -> Iterator[tuple[RawJob, list[Row]]]:
        """Each posting with its stored jobs, matched as JobStore.refresh_seen() does."""
        found = conn.execute(
            text(
                "SELECT job_id, dedup_hash, source, first_seen_basis, salary_min, salary_max,"
                f" salary_currency, salary_basis FROM {self._jobs}"
                " WHERE job_id IN :ids OR dedup_hash IN :hashes"
            ).bindparams(bindparam("ids", expanding=True), bindparam("hashes", expanding=True)),
            {"ids": [j.job_id for j in chunk], "hashes": [j.dedup_hash for j in chunk]},
        )
        by_key: defaultdict[tuple[str, str], dict[str, Row]] = defaultdict(dict)
        for row in map(dict, found.mappings()):
            by_key["id", row["job_id"]][row["job_id"]] = row
            by_key["hash", row["dedup_hash"]][row["job_id"]] = row
        for posting in chunk:
            same_id = by_key.get(("id", posting.job_id), {})
            same_hash = by_key.get(("hash", posting.dedup_hash), {})
            yield posting, list({**same_id, **same_hash}.values())

    def _source_row(self, posting: RawJob, stored: Row) -> Row:
        pay = job_pay(posting)
        seen = self.stamp(posting.scraped_at)
        # A job stored before this table existed may have been on this source for months.
        observed = stored["first_seen_basis"] == "observed"
        return {
            "job_id": stored["job_id"],
            "source": posting.source,
            "source_job_id": posting.job_id,
            "url": posting.url or None,
            "title": posting.title,
            "company": posting.company,
            "location": posting.location,
            "description": posting.description or None,
            "posted_date": posting.posted_date.isoformat() if posting.posted_date else None,
            "raw_pay": raw_pay_json(posting.source_pay),
            "salary_min": pay.low if pay else None,
            "salary_max": pay.high if pay else None,
            "salary_currency": pay.currency if pay else None,
            "salary_basis": pay.basis if pay else None,
            "salary_evidence": pay.evidence if pay else None,
            "first_seen_at": seen,
            "first_seen_basis": "observed" if observed else "no_later_than",
            "last_seen_at": seen,
            "recorded_by": "collection",
        }

    @staticmethod
    def _week_row(row: Row, posting: RawJob) -> Row:
        return {
            "job_id": row["job_id"],
            "source": row["source"],
            "week_start": week_of(posting.scraped_at.date()).isoformat(),
            "first_seen_at": row["last_seen_at"],
            "last_seen_at": row["last_seen_at"],
            "recorded_by": "collection",
        }

    def _confirm_pay(self, conn: Connection, posting: RawJob, stored: Row, basis: Any) -> None:
        """
        Say where the stored pay came from, once its own source shows it again.

        This is how Adzuna pay from before the flag was read stops being "unverified".
        The amounts themselves never change here.
        """
        if basis is None or posting.source != stored["source"]:
            return
        if stored["salary_basis"] not in (None, "unverified"):
            return
        found = stored_basis(
            stored["salary_min"], stored["salary_max"], stored["salary_currency"], job_pay(posting)
        )
        if found in (None, "unverified"):
            return
        conn.execute(
            text(f"UPDATE {self._jobs} SET salary_basis = :basis WHERE job_id = :id"),
            {"basis": found, "id": stored["job_id"]},
        )


def record_sightings(raw_jobs: Sequence[RawJob]) -> RecordResult:
    """Record one run. Never raises: collection must go on without these records."""
    try:
        result = JobRecordStore().record(raw_jobs)
    except Exception as exc:
        logger.error("job_records.failed", error=type(exc).__name__)
        return RecordResult(failed=len(raw_jobs))
    logger.info(
        "job_records.saved",
        recorded=dict(result.recorded),
        unmatched=dict(result.unmatched),
        failed=result.failed,
    )
    return result
