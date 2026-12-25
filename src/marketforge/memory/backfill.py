"""
Fill in the SPEC-004 records for jobs stored before they existed (FR-18).

    python -m marketforge.memory.backfill                 # dry run: reports, writes nothing
    python -m marketforge.memory.backfill --apply
    python -m marketforge.memory.backfill --undo BATCH    # the batch name that --apply printed

It never changes a salary, a date or any other published value. It only fills
empty columns and adds missing records, so a second run changes nothing. Every
change is logged in market.backfill_log with its old value, in the same
transaction. Undo leaves alone whatever collection has written since.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from marketforge.connectors.ats.common import salary_in_text
from marketforge.memory import postgres
from marketforge.memory.job_records import (
    SOURCE_COLUMNS,
    WEEK_COLUMNS,
    insert_sql,
    raw_pay_json,
    week_of,
)
from marketforge.memory.migrations import declared_columns, missing_columns, statements
from marketforge.models.pay import Pay, SourcePay
from marketforge.nlp.pay import source_pay, stored_basis, text_pay
from marketforge.nlp.taxonomy import extract_salary

_CHUNK = 200  # jobs per transaction, so that no lock is held for long
_KEYS = {
    "jobs": ("job_id",),
    "job_sources": ("job_id", "source", "source_job_id"),
    "job_weeks": ("job_id", "source", "week_start"),
}
# These boards have a pay field, so pay that is not in the text came from it.
_PAY_FIELD_IDS = ("lv_", "ash_", "rc_")
# The recruiter agent wrote this line itself, from the older rule's reading.
_OWN_PAY_LINE = re.compile(r"\ASalary from £[\d,]+\n\n")

Row = dict[str, Any]


@dataclass
class Change:
    """One new row, or one new value for an empty (or looser) column."""

    table: str
    key: Row
    values: Row
    old: Row | None = None  # None for a new row


@dataclass
class Report:
    jobs: int = 0
    changes: Counter[str] = field(default_factory=Counter)
    first_seen_from: Counter[str] = field(default_factory=Counter)
    pay: Counter[str] = field(default_factory=Counter)
    weeks: Counter[str] = field(default_factory=Counter)
    doubtful: list[str] = field(default_factory=list)


def _moment(value: Any) -> datetime | None:
    """SQLite gives text in two forms, PostgreSQL gives a datetime. All times are UTC."""
    if value is None:
        return None
    try:
        found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return found.replace(tzinfo=UTC) if found.tzinfo is None else found.astimezone(UTC)


# ── Reading ───────────────────────────────────────────────────────────────────


def _jobs_sql(p: str) -> str:
    """Every job with the earliest traces that it left in other tables."""
    return f"""
        SELECT j.job_id, j.title, j.company, j.location, j.description, j.url, j.source,
               j.posted_date, j.scraped_at, j.salary_min, j.salary_max, j.salary_currency,
               j.first_seen_at, j.first_seen_basis, j.salary_basis,
               s.first_seen AS dedup_store, r.started_at AS its_run, k.extracted AS skill_extraction
        FROM {p}jobs j
        LEFT JOIN {p}seen_jobs s ON s.dedup_hash = j.dedup_hash
        LEFT JOIN {p}pipeline_runs r ON r.run_id = j.run_id
        LEFT JOIN (SELECT job_id, MIN(extracted_at) AS extracted FROM {p}job_skills
                   GROUP BY job_id) k ON k.job_id = j.job_id
        ORDER BY j.job_id
    """


@dataclass
class Records:
    """What is recorded already, so that only the gaps are filled."""

    sources: dict[tuple[str, str, str], Row]
    weeks: set[tuple[str, str]]  # (job, week), on any source

    @classmethod
    def read(cls, conn: Connection, p: str) -> Records:
        sources = conn.execute(
            text(
                "SELECT job_id, source, source_job_id, first_seen_at, first_seen_basis"
                f" FROM {p}job_sources"
            )
        ).mappings()
        weeks = conn.execute(text(f"SELECT DISTINCT job_id, week_start FROM {p}job_weeks"))
        return cls(
            {(r["job_id"], r["source"], r["source_job_id"]): dict(r) for r in sources},
            {(job_id, str(week)[:10]) for job_id, week in weeks},
        )


# ── Deciding ──────────────────────────────────────────────────────────────────


def first_seen(job: Row) -> tuple[datetime, str] | None:
    """The earliest trace of the job, which is only a limit, and where it was found."""
    traces = [
        (moment, name)
        for name in ("dedup_store", "its_run", "skill_extraction", "scraped_at")
        if (moment := _moment(job[name]))
    ]
    return min(traces) if traces else None


def _from_older_text_rule(job: Row, words: str) -> bool:
    """The stored amounts are what the rules before SPEC-004 read in this text."""
    stored = (job["salary_min"], job["salary_max"])
    board = salary_in_text(words)
    readings = (extract_salary(words), (board.low, board.high))
    return any(low is not None and _same(stored, (low, high)) for low, high in readings)


def _same(stored: tuple[Any, Any], read: tuple[float | None, float | None]) -> bool:
    return all(
        old is not None and new is not None and abs(old - new) < 1
        for old, new in zip(stored, read, strict=True)
    )


def pay_reading(job: Row) -> Pay | None:
    """The pay on a stored job under the new rule, or None when it states none we accept."""
    low, high, currency = job["salary_min"], job["salary_max"], job["salary_currency"] or "GBP"
    if low is None and high is None:
        return None
    words = _OWN_PAY_LINE.sub("", job["description"] or "")
    unverified = Pay(low, high, currency, "unverified")
    if _from_older_text_rule(job, words):
        reading = text_pay(words)
        return reading if _basis(job, reading) == "advert_text" else unverified
    # Reed's currency was guessed from the text, so anything but pounds is doubtful.
    from_field = (job["source"] == "reed" and currency == "GBP") or job["job_id"].startswith(
        _PAY_FIELD_IDS
    )
    reading = source_pay(SourcePay(low, high, currency)) if from_field else None
    return reading or unverified


def _basis(job: Row, reading: Pay | None) -> str | None:
    return stored_basis(job["salary_min"], job["salary_max"], job["salary_currency"], reading)


def _source_values(job: Row, seen: datetime, last: datetime, pay: Pay | None) -> Row:
    stored = SourcePay(job["salary_min"], job["salary_max"], job["salary_currency"])
    posted = job["posted_date"]
    return {
        **{c: job[c] for c in ("url", "title", "company", "location", "description")},
        "posted_date": str(posted)[:10] if posted else None,
        "raw_pay": raw_pay_json(stored),
        "salary_min": pay.low if pay else None,
        "salary_max": pay.high if pay else None,
        "salary_currency": pay.currency if pay else None,
        "salary_basis": pay.basis if pay else None,
        "salary_evidence": pay.evidence if pay else None,
        "first_seen_at": seen.isoformat(),
        "first_seen_basis": "no_later_than",
        "last_seen_at": last.isoformat(),
        "recorded_by": "backfill",
    }


def _source_change(job: Row, records: Records, limit: datetime, last: datetime) -> Change | None:
    key = {"job_id": job["job_id"], "source": job["source"], "source_job_id": job["job_id"]}
    known = records.sources.get((key["job_id"], key["source"], key["source_job_id"]))
    if known is None:
        return Change("job_sources", key, _source_values(job, limit, last, pay_reading(job)))
    # Collection saw this older job again before the backfill ran: its limit was too late.
    since = _moment(known["first_seen_at"])
    if known["first_seen_basis"] == "no_later_than" and since and limit < since:
        old = {"first_seen_at": since.isoformat()}
        return Change("job_sources", key, {"first_seen_at": limit.isoformat()}, old)
    return None


def _week_change(job: Row, records: Records, last: datetime) -> Change | None:
    week = week_of(last.date()).isoformat()
    if (job["job_id"], week) in records.weeks:
        return None
    key = {"job_id": job["job_id"], "source": job["source"], "week_start": week}
    seen = last.isoformat()
    values = {"first_seen_at": seen, "last_seen_at": seen, "recorded_by": "backfill"}
    return Change("job_weeks", key, values)


def plan_job(job: Row, records: Records) -> list[Change]:
    """What this job still lacks. Empty when it is complete, or has no date at all."""
    trace = first_seen(job)
    if trace is None:
        return []
    limit, _ = trace
    last = _moment(job["scraped_at"]) or limit
    values: Row = {}
    if job["first_seen_at"] is None:
        values = {"first_seen_at": limit.isoformat(), "first_seen_basis": "no_later_than"}
    basis = _basis(job, pay_reading(job))
    if job["salary_basis"] is None and basis:
        values["salary_basis"] = basis
    found: list[Change | None] = []
    if values:
        key = {"job_id": job["job_id"]}
        found.append(Change("jobs", key, values, dict.fromkeys(values)))
    if "first_seen_at" in values:  # a newer job was recorded when it was stored
        found += [_source_change(job, records, limit, last), _week_change(job, records, last)]
    return [change for change in found if change]


# ── Writing ───────────────────────────────────────────────────────────────────


class Writer:
    """Applies and undoes changes. Every write goes in the log, in the same transaction."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.sqlite = engine.dialect.name == "sqlite"
        self.p = "" if self.sqlite else "market."

    def _stored(self, value: Any) -> Any:
        """SQLite keeps times as text without an offset, like the other tables."""
        if self.sqlite and isinstance(value, str) and value.endswith("+00:00"):
            return value.removesuffix("+00:00")
        return value

    def apply(self, conn: Connection, batch: str, change: Change) -> bool:
        """False when another process has filled the gap in the meantime."""
        written = self._insert(conn, change) if change.old is None else self._update(conn, change)
        if written:
            self._log(conn, batch, change)
        return written

    def _insert(self, conn: Connection, change: Change) -> bool:
        columns = SOURCE_COLUMNS if change.table == "job_sources" else WEEK_COLUMNS
        row = {k: self._stored(v) for k, v in {**change.key, **change.values}.items()}
        sql = insert_sql(f"{self.p}{change.table}", columns)
        # Never used on market.jobs: only these record tables get new rows.
        return conn.execute(text(f"{sql} ON CONFLICT DO NOTHING"), row).rowcount == 1

    def _update(self, conn: Connection, change: Change) -> bool:
        """Only while the row still holds the old values."""
        return self._swap(conn, change.table, change.key, change.old or {}, change.values)

    def _swap(self, conn: Connection, table: str, key: Row, old: Row, new: Row) -> bool:
        where = [f"{c} = :k_{c}" for c in key]
        for column, value in old.items():
            where.append(f"{column} IS NULL" if value is None else f"{column} = :o_{column}")
        params = {
            **{f"k_{c}": v for c, v in key.items()},
            **{f"o_{c}": self._stored(v) for c, v in old.items() if v is not None},
            **{f"n_{c}": self._stored(v) for c, v in new.items()},
        }
        sets = ", ".join(f"{c} = :n_{c}" for c in new)
        sql = f"UPDATE {self.p}{table} SET {sets} WHERE {' AND '.join(where)}"
        return conn.execute(text(sql), params).rowcount == 1

    def _log(self, conn: Connection, batch: str, change: Change) -> None:
        columns = {"*": None} if change.old is None else change.values
        rows = [
            {
                "batch": batch,
                "table_name": change.table,
                "row_key": json.dumps(change.key),
                "column_name": column,
                "old_value": (change.old or {}).get(column),
                "new_value": value,
                "changed_at": self._stored(datetime.now(UTC).isoformat()),
            }
            for column, value in columns.items()
        ]
        conn.execute(text(insert_sql(f"{self.p}backfill_log", tuple(rows[0]))), rows)

    def undo(self, batch: str) -> tuple[int, int]:
        """(undone, kept). Kept: changed by collection since, so the newer value stays."""
        open_entries = f"FROM {self.p}backfill_log WHERE batch = :b AND undone_at IS NULL"
        with self.engine.connect() as conn:
            entries = [
                dict(row)
                for row in conn.execute(
                    text(f"SELECT * {open_entries} ORDER BY id DESC"), {"b": batch}
                ).mappings()
            ]
        undone = 0
        for start in range(0, len(entries), _CHUNK):
            with self.engine.begin() as conn:
                undone += sum(self._undo_entry(conn, e) for e in entries[start : start + _CHUNK])
        return undone, len(entries) - undone

    def _undo_entry(self, conn: Connection, entry: Row) -> bool:
        table, column = entry["table_name"], entry["column_name"]
        key = json.loads(entry["row_key"])
        # Names go into SQL, so they must be ours.
        if set(key) != set(_KEYS[table]) or column not in ("*", *SOURCE_COLUMNS):
            raise ValueError(f"unexpected key in backfill_log: {entry['id']}")
        if column == "*":
            where = " AND ".join(f"{c} = :{c}" for c in key)
            sql = f"DELETE FROM {self.p}{table} WHERE {where} AND recorded_by = 'backfill'"
            done = conn.execute(text(sql), key).rowcount == 1
        else:
            old, new = {column: entry["new_value"]}, {column: entry["old_value"]}
            done = self._swap(conn, table, key, old, new)
        if done:
            now = self._stored(datetime.now(UTC).isoformat())
            sql = f"UPDATE {self.p}backfill_log SET undone_at = :now WHERE id = :id"
            conn.execute(text(sql), {"now": now, "id": entry["id"]})
        return done


# ── The command ───────────────────────────────────────────────────────────────


def _describe(report: Report, job: Row, changes: Sequence[Change]) -> None:
    trace = first_seen(job)
    for change in changes:
        report.changes[f"{change.table}: {'new row' if change.old is None else 'filled in'}"] += 1
        if change.table == "job_weeks":
            report.weeks[change.key["week_start"]] += 1
        if "first_seen_at" in change.values and change.table == "jobs" and trace:
            report.first_seen_from[trace[1]] += 1
        if basis := change.values.get("salary_basis") if change.table == "jobs" else None:
            report.pay[f"{job['source']}: {basis}"] += 1
            if basis == "unverified":
                amounts = f"{job['salary_min']} to {job['salary_max']} {job['salary_currency']}"
                report.doubtful.append(f"{job['job_id']}  {amounts}  {job['title'][:60]}")


def run(engine: Engine, batch: str | None) -> Report:
    """Plan every job, and write it when there is a batch name."""
    writer, report = Writer(engine), Report()
    with engine.connect() as conn:
        jobs = [dict(row) for row in conn.execute(text(_jobs_sql(writer.p))).mappings()]
        records = Records.read(conn, writer.p)
    report.jobs = len(jobs)
    for start in range(0, len(jobs), _CHUNK):
        plans = [(job, plan_job(job, records)) for job in jobs[start : start + _CHUNK]]
        if batch:
            with engine.begin() as conn:
                plans = [(j, [c for c in p if writer.apply(conn, batch, c)]) for j, p in plans]
        for job, changes in plans:
            _describe(report, job, changes)
    return report


def _lines(report: Report, samples: int) -> Iterator[str]:
    yield f"Jobs read: {report.jobs}"
    for title, counts in (
        ("Changes", report.changes),
        ("First seen, a limit taken from", report.first_seen_from),
        ("Stored pay, by source", report.pay),
        ("Weekly records, by week", report.weeks),
    ):
        yield f"\n{title}:"
        yield from (f"  {name:<40} {count}" for name, count in sorted(counts.items()))
        if not counts:
            yield "  none"
    if report.doubtful:
        yield f"\nUnverified pay, {min(samples, len(report.doubtful))} of {len(report.doubtful)}:"
        yield from (f"  {line}" for line in report.doubtful[:samples])


def _arguments(argv: Sequence[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Fill in SPEC-004 records for older jobs.")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--apply", action="store_true", help="write the changes")
    action.add_argument("--undo", metavar="BATCH", help="take back an earlier --apply")
    parser.add_argument("--samples", type=int, default=20, help="doubtful salaries to list")
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    options = _arguments(argv)
    engine = postgres.get_sync_engine()
    declared = declared_columns(statements(postgres._DDL, engine.dialect.name))
    if missing := missing_columns(engine, declared):
        print(f"This database is not up to date ({missing[0][0]}.{missing[0][1]} is missing).")
        print("Start the new release once, then run this again. Nothing was changed.")
        return 2
    print(f"Database: {engine.dialect.name}, {date.today()}")
    if options.undo:
        undone, kept = Writer(engine).undo(options.undo)
        print(f"Undone: {undone}. Kept, because collection has updated them since: {kept}.")
        return 0 if undone or kept else 1
    batch = datetime.now(UTC).strftime("backfill-%Y%m%dT%H%M%S%fZ") if options.apply else None
    if batch:
        print(f"To undo this run: python -m marketforge.memory.backfill --undo {batch}", flush=True)
    print("\n".join(_lines(run(engine, batch), options.samples)))
    print(f"\nWritten as {batch}." if batch else "\nDry run: nothing was changed.")
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
