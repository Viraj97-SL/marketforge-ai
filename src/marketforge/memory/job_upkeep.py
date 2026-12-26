"""
Merge the copies of one job that different sources advertise (SPEC-004 FR-8, FR-10).

A copy gets `merged_into`, which hides it from every list and figure. No row is
deleted, and market.job_sources keeps what each source said. To undo a merge, set
`merged_into` to NULL and `split_from` to the job it was merged into: such a pair is
never merged again.
"""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from datetime import UTC, datetime, timedelta
from itertools import combinations
from typing import Any

import structlog
from sqlalchemy import text
from sqlalchemy.engine import Connection

from marketforge.connectors.adverts import is_single_advert
from marketforge.connectors.company_names import name_key
from marketforge.connectors.places import city_of
from marketforge.memory import postgres
from marketforge.memory.closed_jobs import reopen_seen

logger = structlog.get_logger(__name__)

Row = dict[str, Any]

# Only adverts that are online together can be copies. Agencies use one title for
# many jobs, so an advert from spring and one from winter are two jobs.
SEEN_DAYS = 7
_BEST_SOURCE = ("ats_direct", "reed", "adzuna")
_NOT_A_NAME = ("unknown", "confidential")
_PAY = ("salary_min", "salary_max", "salary_currency", "salary_midpoint", "salary_basis")


def title_key(title: str) -> str:
    """Letters, digits, + and #, so that "C++", "C#" and "C" stay different."""
    kept = "".join(c if c.isalnum() or c in "+#" else " " for c in title.casefold())
    return " ".join(kept.split())


def job_key(job: Row) -> tuple[str, str, str] | None:
    """Company, title and city, or None when one of them is not known."""
    company, title = name_key(job["company"] or ""), title_key(job["title"] or "")
    city = city_of(job["location"])
    if not company or company.startswith(_NOT_A_NAME) or not title or not city:
        return None
    return company, title, city


def _states_pay(job: Row) -> bool:
    """False also for an amount that the source guessed."""
    stated = job["salary_min"] is not None or job["salary_max"] is not None
    return stated and job["salary_basis"] != "estimated"


def _pay_differs(one: Row, other: Row) -> bool:
    """True when both state their pay and the two ranges do not touch."""
    if not (_states_pay(one) and _states_pay(other)):
        return False
    if (one["salary_currency"] or "GBP") != (other["salary_currency"] or "GBP"):
        return True
    ranges = [
        sorted(v for v in (job["salary_min"], job["salary_max"]) if v is not None)
        for job in (one, other)
    ]
    return bool(max(r[0] for r in ranges) > min(r[-1] for r in ranges))


def _rank(job: Row) -> tuple[int, str]:
    source = job["source"]
    place = _BEST_SOURCE.index(source) if source in _BEST_SOURCE else len(_BEST_SOURCE)
    return place, job["job_id"]


def is_one_job(copies: Sequence[Row]) -> bool:
    """
    Whether rows with the same key are clearly one job.

    One source showing the title twice may have two vacancies, so nobody can say
    which of them the other source means.
    """
    sources = [job["source"] for job in copies]
    return (
        len(set(sources)) == len(sources) > 1
        and not any(job["split_from"] for job in copies)
        and not any(_pay_differs(one, other) for one, other in combinations(copies, 2))
    )


def _improvements(kept: Row, copies: Iterable[Row]) -> Row:
    """
    What the kept job takes from its copies. Pay moves as a whole, never in parts.

    Title, company, place and source stay, so that counts by role or source do not
    move. A posted date is only filled when there is none.
    """
    taken: Row = {}
    origin: dict[str, str] = json.loads(kept["field_sources"] or "{}")
    for copy in sorted(copies, key=_rank):
        now = {**kept, **taken}
        better = copy["salary_basis"] == "source_field" and now["salary_basis"] == "advert_text"
        if _states_pay(copy) and (better or not _states_pay(now)):
            taken.update({column: copy[column] for column in _PAY})
            origin["pay"] = copy["job_id"]
        if now["posted_date"] is None and copy["posted_date"] is not None:
            taken["posted_date"] = copy["posted_date"]
            origin["posted_date"] = copy["job_id"]
    return {**taken, "field_sources": json.dumps(origin)} if taken else {}


def _live_jobs(conn: Connection, jobs: str, since: str, is_sqlite: bool) -> list[Row]:
    sources = "field_sources" if is_sqlite else "CAST(field_sources AS TEXT) AS field_sources"
    rows = conn.execute(
        text(
            f"SELECT job_id, title, company, location, source, url, posted_date, {', '.join(_PAY)},"
            f" merged_into, split_from, {sources} FROM {jobs}"
            " WHERE scraped_at >= :since AND missing_since IS NULL"
        ),
        {"since": since},
    ).mappings()
    return [dict(row) for row in rows if is_single_advert(row["source"], row["url"])]


def _merge(conn: Connection, jobs: str, copies: Sequence[Row]) -> int:
    kept, *others = sorted((c for c in copies if c["merged_into"] is None), key=_rank)
    for other in others:
        conn.execute(  # and the copies that were merged into it before
            text(f"UPDATE {jobs} SET merged_into = :kept WHERE job_id = :id OR merged_into = :id"),
            {"kept": kept["job_id"], "id": other["job_id"]},
        )
    better = _improvements(kept, others)
    if better:
        columns = ", ".join(f"{column} = :{column}" for column in better)
        conn.execute(
            text(f"UPDATE {jobs} SET {columns} WHERE job_id = :id"),
            {**better, "id": kept["job_id"]},
        )
    return len(others)


def merge_copies(conn: Connection, prefix: str, now: datetime) -> Counter[str]:
    done: Counter[str] = Counter()
    groups: defaultdict[tuple[str, str, str], list[Row]] = defaultdict(list)
    since = (now - timedelta(days=SEEN_DAYS)).date().isoformat()
    for job in _live_jobs(conn, f"{prefix}jobs", since, not prefix):
        if key := job_key(job):
            groups[key].append(job)
    for copies in groups.values():
        if sum(job["merged_into"] is None for job in copies) < 2:
            continue
        if is_one_job(copies):
            done["merged"] += _merge(conn, f"{prefix}jobs", copies)
        elif len({job["source"] for job in copies}) > 1:
            done["doubtful"] += 1
    return done


def _share_sightings(conn: Connection, prefix: str) -> None:
    """A kept job counts as seen whenever one of its copies was."""
    conn.execute(
        text(f"""
            UPDATE {prefix}jobs AS kept SET scraped_at = (
                SELECT MAX(c.scraped_at) FROM {prefix}jobs c WHERE c.merged_into = kept.job_id)
            WHERE kept.job_id IN (
                SELECT c.merged_into FROM {prefix}jobs c WHERE c.merged_into IS NOT NULL)
            AND kept.scraped_at < (
                SELECT MAX(c.scraped_at) FROM {prefix}jobs c WHERE c.merged_into = kept.job_id)
        """)
    )
    conn.execute(
        text(f"""
            INSERT INTO {prefix}job_weeks
                (job_id, source, week_start, first_seen_at, last_seen_at, recorded_by)
            SELECT c.merged_into, w.source, w.week_start, w.first_seen_at, w.last_seen_at,
                   w.recorded_by
            FROM {prefix}job_weeks w JOIN {prefix}jobs c ON c.job_id = w.job_id
            WHERE c.merged_into IS NOT NULL
            ON CONFLICT DO NOTHING
        """)
    )


def tidy_jobs(now: datetime | None = None) -> None:
    """After each run: merge copies, and open closed jobs that were seen. Never raises."""
    try:
        engine = postgres.get_sync_engine()
        prefix = "" if engine.dialect.name == "sqlite" else "market."
        with engine.begin() as conn:
            done = merge_copies(conn, prefix, now or datetime.now(UTC))
            _share_sightings(conn, prefix)
            reopened = reopen_seen(conn, prefix)
    except Exception as exc:
        logger.error("job_upkeep.failed", error=type(exc).__name__)
        return
    logger.info(
        "job_upkeep.done", merged=done["merged"], doubtful=done["doubtful"], reopened=reopened
    )
