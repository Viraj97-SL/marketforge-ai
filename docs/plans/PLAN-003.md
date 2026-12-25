# PLAN-003: New job-finding arm

| Field | Value |
|---|---|
| Status | Approved (2026-12-25) |
| Spec | [SPEC-003](../specs/SPEC-003-job-finding-arm.md) (approved 2026-12-25) |

## Facts that shape this plan

Checked live on 2026-12-25:

| System | What the feed gives |
|---|---|
| Workable | Country, city, date and full description. No pay field. |
| Recruitee | Country code, city, date, description, and pay with its period and currency |
| Teamtailor | Full `JobPosting` data for each job, which our careers-page reader already understands |
| Personio | Office name but no country, and the description was empty in the sample |
| SmartRecruiters | Not seen with data: the company we tried has no open jobs |

- Three systems are ready to build. Personio needs a way to get descriptions, and SmartRecruiters needs a live sample first.
- The first production run with SPEC-001 is on Tuesday 29 December. Releasing new sources before it would blur its result.
- The finder opens websites it has never seen, so it needs the safe page fetcher first. The network part of that fetcher is included here as T6. The rest of SPEC-005 keeps its own approval.

## Tasks

### Release A: quick win (after the 29 December run is checked)
- [ ] **T1. Workable** (FR-1, FR-3). Parser and tests, then add Luminance and Cleo's second board. Tests: AC-1, AC-2, AC-3.
- [ ] **T2. Stop crawling companies with a board** (FR-2). Correct or drop the 8 pages that did not load. Tests: AC-3.
- [ ] **T3. Growth note** (FR-18). Update the date shown on the charts.

### Release B: more systems
- [ ] **T4. Recruitee, Teamtailor, Personio, SmartRecruiters** (FR-1). XML is parsed with external entities off. If Personio gives no descriptions, its jobs are kept by title and place only, and I report it. Tests: AC-1, AC-2.
- [ ] **T5. Boards table** (FR-7, FR-17). `market.company_boards`, filled from today's list, and `market.jobs.found_by`. Tested on SQLite and PostgreSQL.

### Release C: the finder
- [ ] **T6. Safe page fetcher.** Public addresses only, checked again on every redirect, with limits on size and time. The careers-page reader moves to it too.
- [x] **T7. Board finder** (FR-4 to FR-6). Detect, confirm through the feed, and compare names. Doubtful matches wait in a list. Tests: AC-4 to AC-7.
- [x] **T8. Rechecks and funding news** (FR-8, FR-9). Collection runs twice a week and already asks every board, so its answers are the checks. Tests: AC-8.
- [ ] **T9. Find more companies.** Run the finder over a list of UK AI employers taken from our own stored jobs, then report how many boards were found and how many companies are left. The command is ready (below). It has not been run, because that needs the production database and open network access.

```
python -m marketforge.agents.data_collection.find_boards --search --limit 100          # report only
python -m marketforge.agents.data_collection.find_boards --file companies.csv --save   # company,website
```

Stored jobs rarely give a company's website. `--search` looks each one up with Tavily, at one search per company, up to `TAVILY_DAILY_QUOTA` (100). A board found that way is accepted only if its feed also has a UK AI job. Set a pending board to `active` to accept it, or to `paused` to refuse it.

### Then stop
- [ ] **T10. Decide on the AI scraper.** With T9's numbers, I propose a separate plan for FR-10 to FR-16. The plan is [PLAN-004](PLAN-004.md). It was written before T9 was run, so those numbers are still missing.

## Test plan

- Tests come first and use small recorded replies. None call the network.
- Messy inputs on purpose: embed links, investor portfolio pages, "London, Ontario", one company under two names, and an empty SmartRecruiters reply.
- Before each release, one read-only live run into a throwaway database.

## Risks

- **Counts rise and look like growth.** T3's note, as in SPEC-001.
- **The weekly trend is still wrong.** That is SPEC-004's job. More sources make its approval more urgent.
- **A wrong board is attached to a company.** Names must match, and a doubtful match waits for the owner.
- **150 boards may be out of reach.** T9 gives the real number.

## Rollback

Release A and B: revert the commit and restore the previous pin. The new table and column can stay, because old code ignores them. Release C: switch the finder off by setting.

## What approval covers

T1 to T9 through to release. It does not cover the AI scraper (T10) or the `robots.txt` rules in SPEC-005.
