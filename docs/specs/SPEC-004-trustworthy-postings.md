# SPEC-004: Trustworthy postings

| Field | Value |
|---|---|
| Status | Closed (2026-12-26). Built: records, pay rule, backfill, merging, closing and `status`. Dropped: FR-4 and FR-5 as written, FR-7, FR-9, FR-14, FR-15. See [PLAN-005](../plans/PLAN-005.md) |
| Owner | Viraj |
| Created / Updated | 2026-12-24 |
| Related | [SPEC-001](SPEC-001-repair-collection-and-models.md), SPEC-005 (crawler hardening, separate) |

## 1. Problem

We store each job once and refresh one date. We cannot say when a job first appeared, whether it is still open, or which site a value came from. "Run" means the code was executed on 2026-12-24 against a throwaway SQLite database. "Read" means the code was read only.

- **Trends are already wrong (run).** Seeing a job again moves `scraped_at` into this week and so removes the job from last week. With 10 Python jobs last week and 8 of them seen again, the code compares 8 with 2 and calls Python "rising". It fell.
- **Pay is misread (run).** `extract_salary` reads "Up to £500 budget for your home office" as £500,000 and "£50k life cover" as £50,000. The stricter company-board rule is better, but still reads "Competitive salary, up to £25,000 relocation" as pay and misses "Salary £60,000 - £75,000 plus car allowance".
- **Some pay may be estimated.** Adzuna is reported to flag salaries it predicted itself [8], and our parser never reads that flag (read). **Currency is guessed from any text (run):** "Join our $2bn company. Salary £70,000" is marked USD, so real pound pay is dropped.
- **Cities are merged (run).** The same company and title in London and Manchester becomes one job, on every source and not only on company boards. The similarity checks ignore location. **Merging also loses data (run):** When Adzuna supplies pay for a stored Reed job that has none, the pay is thrown away.
- **Startup migrations can fail silently.** `init_database` hides every error (read). On SQLite it reads the wrong word as the column name, so it never adds a column to an old table (run).

## 2. Goals and success metrics

- G1: Every job has first seen, last seen and source records, and says when a date is only a limit.
- G2: No job is marked closed because of a blocked, failed or capped source.
- G3: No figure moves because of this release without a visible method-change marker.
- G4: No estimated, guessed or non-GBP pay enters pound statistics.

## 3. Non-goals

- Proving that an advert is fake. We show signals only.
- New sources, `robots.txt` enforcement and network hardening (SPEC-005). Re-extracting skills when a better description arrives, or rebuilding past weekly snapshots.
- Matching a recruiter's anonymous advert to the real employer. That would be a guess.

## 4. Users and stories

- As a dashboard visitor, I want to know how long an advert has been up, and I want a rise to mean more jobs, not a change in how we count.
- As the owner, I want to trace every pay figure to the source that stated it.

## 5. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-1 | Each job MUST keep one source record per source and source job ID: URL, raw values, posted date, first seen and last seen. | P0 |
| FR-2 | First seen MUST carry a basis: `observed` or `no_later_than`. Last seen MUST stay `scraped_at`, and only collection may refresh it. A link check MUST NOT. | P0 |
| FR-3 | Each run MUST record which jobs each source showed in that week. Weekly counts and comparisons MUST use these records, so a past week never changes. | P0 |
| FR-4 | Rising, declining and momentum figures MUST compare two complete weeks under the same method, and MUST be withheld with a reason if a source was blocked, failed, paused or off in either week. A partly read source is allowed but noted. | P0 |
| FR-5 | A 30-day or 90-day fallback MUST NOT be saved as a week's count. A week with no collection has no snapshot. | P0 |
| FR-6 | A job MUST be closed only on positive evidence (section 8), and MUST reopen if it is seen again. Absence from Reed or Adzuna search results MUST NOT count as evidence. | P0 |
| FR-7 | Link checks MUST be polite, capped and switchable (`LINK_CHECK_ENABLED`). They MUST run after the weekly figures are saved. A block or error means "unknown", never "closed". | P0 |
| FR-8 | Jobs from different sources MUST merge only when normalised company, normalised title and city all match. Doubtful pairs stay separate. | P0 |
| FR-9 | The same title in two cities MUST be two jobs, on every source. One advert listing several cities stays one job. | P0 |
| FR-10 | A merge MUST keep the best value for each field and record its source. All raw values are kept. | P0 |
| FR-11 | One shared pay rule MUST serve all sources. It judges each amount by the words next to it, not by the whole sentence. | P0 |
| FR-12 | Pay MUST carry a basis: `source_field`, `advert_text`, `estimated` or `unverified`. Only the first two, in GBP, may enter pound statistics. | P0 |
| FR-13 | Currency MUST come from the source field, or from the pay amount itself, never from other text. | P0 |
| FR-14 | A quality score MUST show how many of 8 stated checks pass, and which. It MUST NOT filter or weight any statistic. | P1 |
| FR-15 | A "possibly stale" label MUST show its reasons and the words "a signal, not proof". It MUST NOT use "fake" or "ghost". | P1 |
| FR-16 | The jobs API MUST add these fields without changing existing ones. A `status` filter offers `open`, `closed` and `all`, with `all` as the default. | P1 |
| FR-17 | Startup MUST stop with a clear error if a required column is missing, on both databases. | P0 |
| FR-18 | The backfill MUST be a separate command with a dry run. It is repeatable and saves every old value it changes. | P0 |
| FR-19 | Each snapshot MUST store its method version. Growth across two versions MUST be null, not zero. | P0 |

## 6. Acceptance criteria

- AC-1 (FR-1, FR-10): Given a stored Reed job without pay, when Adzuna shows it with stated pay of £70,000 to £80,000, then one job has that pay, credited to Adzuna, and two source records.
- AC-2 (FR-2): Given a job last seen 20 days ago, when a link check finds it live, then `scraped_at` and this week's count do not change.
- AC-3 (FR-3): Given 10 Python jobs last week and 8 of them seen again this week, then the counts are 10 and 8, and Python is not "rising".
- AC-4 (FR-4): Given Reed was blocked on Thursday, then no trend is published and the reason names Reed.
- AC-5 (FR-5): Given Monday's analysis before any collection, then no row is written for the new week and last week's row is unchanged.
- AC-6 (FR-6): Given a job missing from ten Reed runs in a row, then it is not closed. Given it returns after being closed, then it is open and the closure stays in its history.
- AC-7 (FR-6): Given a posting missing from two good reads of its Greenhouse board, then it is closed. If one read returned 503, or the posting was only renamed to a non-AI title, then it is not.
- AC-8 (FR-7): Given 403, 429, 503, a timeout, a CAPTCHA page and a redirect to a search page, then each gives "unknown". A 429 also stops that host for the run.
- AC-9 (FR-8): Given "Acme Ltd, ML Engineer, London" and "ACME Limited, ML Engineer, London, UK" from two sources, then they merge. "Senior ML Engineer", location "UK", or employer "Unknown" does not merge.
- AC-10 (FR-9): Given "ML Engineer" at Acme in London and in Manchester on one board, then two jobs are stored, in either order of arrival.
- AC-11 (FR-10): Given £60,000 to £70,000 from one source and £65,000 to £90,000 from another, then one whole pair is used. £60,000 to £90,000 is never stored.
- AC-12 (FR-11): Given these texts, then none gives pay: "Up to £500 budget for your home office", "£500 - £1,000 training allowance", "£50k life cover", "Competitive salary, up to £25,000 relocation", "raised £25 million", "£500 per day".
- AC-13 (FR-11): Given these texts, then pay is read correctly: "Salary £60,000 - £75,000 plus car allowance", "£5k sign-on bonus and base salary £95k", "Salary £60,000 per annum plus £40 per day travel allowance", "Salary: £60,000-70,000".
- AC-14 (FR-12): Given an Adzuna salary flagged as predicted, then it is stored as `estimated`, is not shown as the employer's pay and enters no percentile.
- AC-15 (FR-13): Given "Join our $2bn company. Salary £70,000", then currency is GBP. Given "$150k base, London", then it is USD and enters no pound statistic.
- AC-16 (FR-14, FR-15): Given a posted date 74 days ago, then the label reads "Possibly stale: posted 74 days ago. This is a signal, not proof." Every published statistic is the same with or without it.
- AC-17 (FR-15): Given one job with three Reed IDs and three posted dates over 40 days, then the label says it was reposted twice. Given the same Reed ID seen for 40 days, then it is not a repost and there is no label.
- AC-18 (FR-16): Given the existing API tests, then they pass unchanged. A job with a `no_later_than` date never shows it as a first-seen date.
- AC-19 (FR-17): Given an old-format database, when the app starts, then all columns exist. If one cannot be added, startup fails and names it.
- AC-20 (FR-18): Given two backfill runs, then the second changes nothing. Undo restores every changed value.
- AC-21 (FR-19): Given last week on method 1 and this week on method 2, then growth is null and the history shows a marker.

## 7. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Politeness | One link check at a time per host, at most one a second, one attempt per job per run, an honest user agent, and `Retry-After` obeyed. No proxies, browser disguise or CAPTCHA solving. |
| NFR-2 | Performance | Link checks stop after 10 minutes. The jobs endpoint makes no extra query per job. |
| NFR-3 | Reliability | A failed link check or merge never stops collection or changes weekly figures. |
| NFR-4 | Data safety | `ON CONFLICT DO NOTHING` is never used on `market.jobs`. No job row is deleted. |
| NFR-5 | Observability | One log line per run with counts merged, split, closed, reopened and unknown, for each source. |
| NFR-6 | Quality | 90% coverage on changed lines. Every query is tested on SQLite and PostgreSQL. No live calls in tests. |

## 8. Interfaces and data

**Tables.** New: `market.job_sources` (FR-1), `market.job_weeks` (job, source, week) and `market.backfill_log` (old values). New columns on `market.jobs`: `first_seen_at`, `first_seen_basis`, `closed_on`, `closed_reason`, `salary_basis`, `field_sources`, `merged_into`, `split_from`. New columns on `market.weekly_snapshots`: `method_version`, `source_coverage`. Age, score and label are worked out when read, because they change daily. `dedup_hash` does not change.

**Evidence that a job closed**

| Source | Closed when | Never evidence |
|---|---|---|
| Greenhouse, Lever, Ashby | ID missing from the full, unfiltered board in two good reads on different days | A failed board, or our own title or UK filter |
| Reed | Details API returns a past expiry date, or a blank job on two different days | Absence from search: each of the 16 queries returns at most 50 results |
| Adzuna | Never | Absence: we only ask for adverts up to 8 days old |
| Other boards, career pages | 404 or 410 on two different days, or the page's own `validThrough` date has passed | Any other page or status |

A job on several sources closes only when every source that can be checked says closed, and no source has seen it since. `closed_on` is shown as "closed by", because the true date lies between last seen and the check. A page that loads is not proof that the job is open.

- **Link checks.** Company boards need none, because collection already reads the full list. Adzuna links are not followed: its terms restrict contacting listing providers directly [7]. Reed uses its API, not its web pages, with at most 300 checks a run. Jobs not seen in the latest run go first, oldest check first. If all 2,192 needed a check, that would take 8 runs, or 4 weeks. The Reed quota must be counted across the whole run: today each query creates its own counter, so the limit of 400 is never applied (read).
- **Merge order.** The employer's own board wins, then Reed, then Adzuna, then other boards. A `source_field` beats `advert_text`. Pay moves as a whole: minimum, maximum, currency and basis. Title, company, location and `source` keep their stored values, so role and source counts do not shift. A posted date is only filled when empty, because rolling windows use it.
- **Quality score.** One point each: pay stated; posted date known; city named or remote; work model known; description of 150 characters or more; employer named; on the employer's own board or two sources; seen or confirmed live in the last 14 days. Shown as "6 of 8", with the missing items listed. It measures how complete our record is, not how good the job is.
- **Possibly stale.** The label appears at 60 days or older, or at 30 days or older with two or more reposts. A repost is a new ID on the same source, for the same job, with a later posted date. Age uses the earliest posted date on any source, or else first seen. If only a limit is known, the text says "at least N days".

**Research.** The pages below could not be opened from the writing environment. Every cited point in this spec comes from a search extract and MUST be checked against its page before approval.

- Older listings are less likely to be real vacancies [1], which is the best support for using age. A study of Glassdoor reviews estimates that up to 21% of adverts may be ghost jobs [2]. Greenhouse reports 18% to 22% on its platform [3]. Neither is a UK rate, so we will not publish one.
- Lightcast expires a single advert after at most 60 days and matches on title, company and location [4]. This is our precedent for 60 days and for FR-9, though its pages give differing limits.
- The ONS guide describes one-year closure, level shifts when a source changes, and a scraping fault that wrongly expired live adverts [5]. That fault is the reason for FR-6. Google tells sites to mark expired jobs with a past `validThrough`, or to return 404 or 410 [6]. We found no good study of reposting as a signal. So reposts only lower the age limit, and never trigger the label alone.

[1] [Albrecht, Decreuse and Vroman](https://repec.iza.org/dp13704.pdf) · [2] [Ng, 2024](https://arxiv.org/abs/2410.21771) · [3] [Greenhouse, 2024](https://www.greenhouse.com/blog/greenhouse-2024-state-of-job-hunting-report) · [4] [Expiry](https://kb.lightcast.io/en/articles/7124903-job-postings-expiration), [duplicates](https://kb.lightcast.io/en/articles/6957661-how-does-lightcast-handle-duplicate-postings) · [5] [ONS Textkernel guide](https://www.ons.gov.uk/employmentandlabourmarket/peopleinwork/employmentandemployeetypes/methodologies/measuringlabourdemandvolumesacrosstheukusingtextkerneldatauserguide) · [6] [Google](https://developers.google.com/search/docs/appearance/structured-data/job-posting) · [7] [Adzuna terms](https://developer.adzuna.com/docs/terms_of_service) · [8] [third-party guide](https://jobspipe.dev/blog/adzuna-api), not confirmed by Adzuna's own pages

## 9. Effect on published figures

| Change | What moves | How we avoid a false jump |
|---|---|---|
| Weekly records (FR-3) | This week's count: no change. Last week's stops shrinking, so false "rising" skills disappear | Trends are withheld until two complete weeks exist |
| Fallback removed (FR-5) | Monday's row, which can hold a 30-day total (run), is no longer written | The site keeps showing the last complete week |
| Cities split (FR-9) | Job, city, role and skill counts rise | New rows are marked `split_from`, so the old method can still be counted |
| Duplicates merged (FR-8) | All-time and weekly counts fall slightly | `merged_into` hides a row and never deletes it |
| Pay cleaned (FR-11 to FR-13) | Samples shrink and percentiles may move either way. `/market/salary` is all-time, so it moves at once | Before-and-after figures are recorded, and the site shows a dated note |
| Closed jobs (FR-6) | Nothing. A job seen this week still counts this week | "Open now" is a new, separate figure |

Both methods are calculated side by side for two complete weeks, and only method 1 is published. The size of each change is unknown until then. Past snapshots stay as published and are marked method 1.

**Existing rows (2,418).** Their true first-seen date is unknown and stays unknown. The backfill:

1. Sets `first_seen_at` to the earliest of `seen_jobs.first_seen`, the start of the run that stored the job, its first skill extraction, and `scraped_at`. The basis is `no_later_than`. The site says "in our data since at least".
2. Creates one source record from the row, and one weekly record for the week of its `scraped_at`. Earlier weeks cannot be rebuilt and are not filled in.
3. Checks pay. If stored pay equals what the old text rule gives for that description, it is tested with the new rule. A pass is `advert_text`. A fail is `unverified`: the value is kept but not shown, and leaves the statistics under method 2. Other Reed pay is `source_field`. All other Adzuna pay is `unverified` until seen again, because the flag was never stored.
4. Marks clear cross-source duplicates with `merged_into`. Lost cities are not invented; they appear when next collected.

## 10. Assumptions and risks

- A1: Not checked: production data, PostgreSQL behaviour, and live Reed or Adzuna responses. The 2,418 and 2,192 figures come from the owner. Reed's details API returns a blank job for an unknown ID, according to a search extract of its page. The expiry field is unconfirmed. Record one real response first. If it differs, Reed jobs stay "unknown".
- R1: A wrong merge hides a real job. The rules are strict, the merge can be undone, and the owner reviews 50 merged pairs before release.
- R2: Stricter pay rules lose some real pay, such as a bare "£60k - £80k". An honest gap is better than a wrong figure. Evergreen adverts may look stale, so the label gives reasons and does not accuse.
- R3: One missed query would count merged rows again. A test checks every query that counts jobs.

## 11. Open questions

Answered on 2026-12-25: Q1 60 days, Q2 yes, Q4 yes, Q5 yes, Q6 the checklist and not a grade. Q3: Reed's details API stays off until the owner confirms the terms.

- Q1: Is 60 days right for "possibly stale", or 30? Recommend 60. Thirty days would label many normal vacancies, and the evidence for it is weaker.
- Q2: Should the site hide closed jobs? Recommend yes on the site (`status=open`), with the API default left at `all`, so totals do not drop.
- Q3: May we use Reed's details API for up to 300 checks a run? Recommend yes, after you confirm that your Reed terms and quota allow it. Until then, leave it off.
- Q4: Should doubtful old pay leave the statistics at once? Recommend yes, with a dated note, even though the sample shrinks.
- Q5: Is a gap in trends of about two weeks acceptable? Recommend yes. The current trends are wrong, so hide them now rather than at release.
- Q6: Should the quality score be public? Recommend showing the checklist, not a grade, because visitors may read a grade as a view of the employer.

## 12. Rollout and rollback

1. Fix startup migrations (FR-17), add the tables and columns, and start recording sources and weeks. New jobs keep both the old and the new pay reading, so published figures do not change yet.
2. Take a database backup. Run the backfill as a dry run, let the owner review the report, then run it.
3. Compare both methods for two complete weeks. The owner approves the differences.
4. Set `POSTINGS_METHOD=2` with the marker and note. Turn on link checks last, starting with 50 a run.

Rollback: set `POSTINGS_METHOD=1`, which leaves out `split_from` rows and counts `merged_into` rows again. Set `LINK_CHECK_ENABLED=false`. Run the backfill undo. The new columns can stay unused.

## 13. Traceability

| Requirement | Acceptance criteria | Planned tests | Status |
|---|---|---|---|
| FR-1, FR-2, FR-8 to FR-10 | AC-1, AC-2, AC-9 to AC-11 | `tests/test_memory/test_job_records.py`, `tests/test_memory/test_job_upkeep.py` | Built, without splitting by city (FR-9) |
| FR-3 to FR-5, FR-19 | AC-3 to AC-5, AC-21 | `tests/test_agents/test_weekly_method.py` | Weekly records and method version built, method 2 dropped |
| FR-6, FR-7, NFR-1 to NFR-3, NFR-5 | AC-2, AC-6 to AC-8 | `tests/test_memory/test_job_upkeep.py` | Closing built, link checks (FR-7) dropped |
| FR-11 to FR-13 | AC-12 to AC-15 | `tests/test_nlp/test_pay_rule.py` | Rule built, recorded only until method 2 |
| FR-14 to FR-16 | AC-16 to AC-18 | `tests/test_memory/test_job_upkeep.py` | `status` built (FR-16), the others dropped |
| FR-17, FR-18, NFR-4, NFR-6 | AC-19, AC-20 | `tests/test_memory/test_migrations.py`, `tests/test_memory/test_backfill.py` | Built |
