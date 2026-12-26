# PLAN-005: Trustworthy postings

| Field | Value |
|---|---|
| Status | Closed on 2026-12-26. Merging, closing and the open list are built. The rest is dropped, see below |
| Spec | [SPEC-004](../specs/SPEC-004-trustworthy-postings.md) (approved 2026-12-25) |

## Facts that shape this plan

- The documentation pages of Adzuna and Reed could not be opened from the build environment. **Unconfirmed:** that Adzuna sends `salary_is_predicted`, in what form, and that it is in every reply; that its `/gb/` pay is yearly and in pounds; whether a Reed search result names a currency; and whether Reed's amounts can be daily rates.
- So the code accepts any usual form of the flag, and pay without it is `unverified`. Reed pay is taken as pounds unless the reply says otherwise. An amount that cannot be a year's pay gives no reading.
- One release can run next to the previous one: the API and the worker start at different times. So columns are only added, and each has no value or a constant default.

## Tasks

### Release 1: record, change nothing visible (rollout step 1)
- [x] **T1. Migrations that fail loudly** (FR-17). The `CREATE TABLE` statements are the only list of columns. Tests: AC-19.
- [x] **T2. One pay rule** (FR-11 to FR-13). Tests: AC-12 to AC-15.
- [x] **T3. Source and weekly records** (FR-1 to FR-3, FR-10 raw values, FR-19). Tests: AC-1 and AC-3 as far as records go.
- [x] **T4. Proof that nothing published moved.** The old code's output is a file that the new code must reproduce.
- [x] **T5. Backfill command** (FR-18), with a dry run and undo. Tests: AC-20. In its own pull request.

### Release 2: backfill (rollout step 2)
- [x] **T6.** Back up the database, then run the dry run. The owner reads the report, then it is applied. Done on 2026-12-26 as `backfill-20261226T132753930095Z`: 3,453 jobs read, 3,302 filled in. A second dry run found nothing left.
- Dropped: **T7.** Read one real Adzuna and one real Reed reply, and settle the unconfirmed points above.
- [x] **T8.** Mark clear duplicates with `merged_into`. Every collection run does this, so no backfill step is needed.

### Release 3: both methods side by side (rollout step 3)
- [x] **T9. Merge** (FR-8, FR-10), in `memory/job_upkeep.py`. Tests: AC-9.
- Dropped: **T10. Weekly figures by method 2** (FR-4, FR-5, FR-12, FR-19). `source_coverage`, withheld trends, no 30-day fallback. Tests: AC-3 to AC-5, AC-21.
- Dropped: **T11.** Compare for two complete weeks. The owner approves the differences.

### Release 4: switch (rollout step 4)
- Dropped: **T12.** `POSTINGS_METHOD=2`, with the marker and the dated note.
- [x] **T13. API fields** (FR-16): `status` and `closed_on`, and the `status` filter.
- [x] **T14. Closing** (FR-6), from company boards only, in `memory/closed_jobs.py`. Tests: AC-6, AC-7.

### How it was built (2026-12-26)

The owner asked to finish duplicates and closed jobs and then close this plan. Two rules became stricter after a look at the 3,198 public adverts. 23 groups had the same company, title and city on several sources, but some joined an agency's advert from April with one from December.

- Copies merge only when both were seen in the last 7 days, each source has one of them, and their pay does not contradict. This leaves about a dozen of the 23 groups.
- `open` means seen in the last 60 days and not known to be closed. 1,600 of the 3,198 adverts are older. They are `unconfirmed`, not `closed`, because nothing proves that they closed.

Dropped, and not planned: the side-by-side method 2 with `POSTINGS_METHOD=2` (T10 to T12), splitting one title into cities (FR-9), link checks and Reed's details API (FR-7), the quality score and the "possibly stale" label (FR-14, FR-15), and T7. The owner's review of 50 pairs did not take place, as there are far fewer.

## How release 1 stores it

| Where | What |
|---|---|
| `jobs.salary_*` | The old reading, as before. Everything published uses it |
| `jobs.salary_basis` | How far that stored pay can be trusted. `unverified` when the new rule disagrees |
| `job_sources` | One row per job, source and source ID: the raw values and the new reading |
| `job_weeks` | One row per job, source and week |

A posting that the old duplicate check drops has no job row, so it is only counted in the log line `job_records.saved`. London and Manchester copies start to be recorded in release 3.

## Backfill

Run it where the production database settings are, after release 1 has started once:

```
python -m marketforge.memory.backfill                # dry run
python -m marketforge.memory.backfill --apply        # prints the batch name
python -m marketforge.memory.backfill --undo BATCH
```

## Risks

- **Startup can now stop.** That is FR-17, but a fault that was hidden in production would show at the release. Release the worker or the API first, not both, and keep the previous version ready.
- **A busy table.** Adding a column waits at most 3 seconds, tries 8 times, and then stops startup. Do not release during a collection run.
- **Rows without a first date** are written only by old code during the release. The backfill covers them.

## Rollback

Restore the previous version. It ignores the new tables and columns; this was tested with the previous release on PostgreSQL 16. Undo the backfill only if its records are wrong.
