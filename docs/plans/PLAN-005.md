# PLAN-005: Trustworthy postings

| Field | Value |
|---|---|
| Status | Releases 1 and 2 (T6) done. The others need their own go-ahead |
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
- [ ] **T7.** Read one real Adzuna and one real Reed reply, and settle the unconfirmed points above.
- [ ] **T8.** Mark clear duplicates with `merged_into` (the backfill's step 4), after T9.

### Release 3: both methods side by side (rollout step 3)
- [ ] **T9. Merge and split** (FR-8 to FR-10). Tests: AC-1, AC-9 to AC-11. The owner reviews 50 merged pairs.
- [ ] **T10. Weekly figures by method 2** (FR-4, FR-5, FR-12, FR-19). `source_coverage`, withheld trends, no 30-day fallback. Tests: AC-3 to AC-5, AC-21.
- [ ] **T11.** Compare for two complete weeks. The owner approves the differences.

### Release 4: switch (rollout step 4)
- [ ] **T12.** `POSTINGS_METHOD=2`, with the marker and the dated note.
- [ ] **T13. API fields** (FR-14 to FR-16). First seen, status, pay basis, checklist and label. Tests: AC-16 to AC-18.
- [ ] **T14. Closing and link checks** (FR-6, FR-7), last, from 50 a run. Reed's details API stays off until the owner confirms the terms. Tests: AC-2, AC-6 to AC-8.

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
