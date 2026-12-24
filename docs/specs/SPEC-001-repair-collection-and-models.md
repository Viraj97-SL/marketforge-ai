# SPEC-001: Repair job collection and update LLM models

| Field | Value |
|---|---|
| Status | Approved (2026-12-24) |
| Owner | Viraj |
| Created / Updated | 2026-12-24 |
| Related | [PLAN-001](../plans/PLAN-001.md), [ADR-0001](../adr/0001-gemini-model-choice.md) |

## 1. Problem

Collection is losing jobs without reporting it, and the configured LLM models are past their shutdown date.

- Greenhouse and Ashby are called on URLs that return 404 and 401. `except: return []` turns both into "no jobs".
- None of the 10 Lever names, and only 4 of the 22 Greenhouse names, exist on the correct endpoints (checked 2026-12-24).
- The backend worker runs `agents/graphs/data_collection.py`, which never refreshes `scraped_at` for jobs seen again. That fix exists only in `lead_agent.py`.
- `gemini-2.5-flash` and `gemini-2.5-pro` had a shutdown date of 2026-12-01. Google documents that it reroutes those calls. Our check on 2026-12-24 found they fail instead with "model not found".

## 2. Goals and success metrics

- G1: Greenhouse and Ashby both return jobs in a real run. Baseline: 0 from either, because the URLs are dead.
- G2: Every configured company name resolves, or is reported by name as not found.
- G3: 100% of jobs seen again in a run have `scraped_at` refreshed.
- G4: Every LLM call uses a current stable model and records its cost.

## 3. Non-goals

- New sources and the AI scraper (Phase 2).
- Closed-job tracking and quality scores (Phase 3).
- `robots.txt` enforcement and crawler hardening (Phase 4).
- Clearing the 1,460 existing lint errors. New and changed lines must be clean.

## 4. Users and stories

- As a dashboard visitor, I want counts that include every live job we saw this week, so that trends are real.
- As the owner, I want to know which source failed and why, so that a dead URL does not go unnoticed.

## 5. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-1 | Greenhouse, Lever and Ashby MUST be fetched with their documented public GET endpoints. | P0 |
| FR-2 | The company list MUST hold only names verified against a live board, each stored with its platform and display name. | P0 |
| FR-3 | Job IDs MUST be the same across runs. Python's `hash()` MUST NOT be used for IDs. | P0 |
| FR-4 | Direct company jobs MUST be kept only if their location is in the UK, or is remote and open to the UK. Location MUST come from the source. | P0 |
| FR-5 | Direct company jobs MUST be judged mainly on title, so that a sales role at an AI company is not counted as an AI role. | P0 |
| FR-6 | The production pipeline MUST refresh `scraped_at` for every job seen again, matching on `job_id` or `dedup_hash`. | P0 |
| FR-7 | A new job MUST be marked as seen only after it is saved, so that a failed write is retried next run. | P1 |
| FR-8 | Each source MUST report one outcome: `ok`, `empty`, `partial`, `blocked` or `failed`, with a reason. | P0 |
| FR-9 | A source with three zero-yield runs MUST be retried after a cooldown, never disabled for good. Sources already disabled MUST be retried on the first run after release. | P0 |
| FR-10 | A sharp fall in a source's yield MUST write an alert to `market.alert_log`. No emails are sent. | P1 |
| FR-11 | Salary, posted date and work model MUST be stored when the source supplies them, with the real currency and pay period. | P1 |
| FR-12 | Adzuna MUST have an on/off setting, and its jobs MUST show the Adzuna attribution its terms ask for. | P1 |
| FR-13 | The fast model MUST default to `gemini-3.5-flash-lite` and the deep model to `gemini-3.8-flash`, both changeable by environment variable. | P0 |
| FR-14 | All Gemini calls MUST go through one shared factory that omits `temperature` and attaches cost tracking. | P0 |
| FR-15 | Response text MUST be read correctly whether the model returns a string or a list of content blocks. | P0 |
| FR-16 | The price table MUST cover both models, including the 3.8 Flash increase on 2027-01-01. An unknown model MUST log a warning. | P1 |
| FR-17 | The unused `google-generativeai` package MUST be removed. | P2 |

## 6. Acceptance criteria

- AC-1 (FR-1): Given recorded responses from each platform, when the agent runs, then it requests the documented URL and returns the parsed jobs.
- AC-2 (FR-2): Given a name that returns 404, when the agent runs, then that name appears in the outcome and the other names still return jobs.
- AC-3 (FR-3): Given the same posting parsed in two separate Python processes, then both produce the same `job_id`.
- AC-4 (FR-4): Given postings in London, New York, "Remote (UK)" and "Remote (US)", then only London and "Remote (UK)" are kept.
- AC-5 (FR-5): Given "Account Executive" and "Machine Learning Engineer" at an AI company, both with descriptions that mention LLMs, then only the second is kept.
- AC-6 (FR-6): Given a stored job with an old `scraped_at` and an old-style ID, when the production graph sees it again, then its `scraped_at` is current and no duplicate row exists.
- AC-7 (FR-7): Given a database write that fails, when the next run sees the same job, then the job is saved.
- AC-8 (FR-8): Given a 401, a 429, a timeout and a valid empty board, then the outcomes are `blocked`, `blocked`, `failed` and `empty`.
- AC-9 (FR-9): Given a source disabled under the old format, when the next run plans, then the source is active.
- AC-10 (FR-10): Given yields of 50, 48 and 52 followed by 5, then one alert row is written.
- AC-11 (FR-11): Given an Ashby job with a GBP yearly range, then minimum, maximum and currency are stored. A USD range is never stored as GBP.
- AC-12 (FR-12): Given Adzuna is switched off, then it is not called and is reported as switched off, not as failed.
- AC-13 (FR-13, FR-14): Given any LLM call site, then it uses the factory, the configured model and no `temperature`.
- AC-14 (FR-15): Given a string response and a block-list response, then both give the same text.
- AC-15 (FR-14, FR-16): Given a response with token counts, then a non-zero cost is recorded at the price in force on that date.
- AC-16 (FR-17): Given a clean install, then all imports succeed without `google-generativeai`.

## 7. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Performance | Direct company collection finishes within 3 minutes, with at most 6 requests at once. |
| NFR-2 | Security | No secrets, tokens or CV text in logs. Company names are validated before they go into a URL. |
| NFR-3 | Reliability | One failing company or source never stops the others. |
| NFR-4 | Observability | One structured log line per source with outcome, count, duration and reason. |
| NFR-5 | Cost | The existing $2.00 cap per run applies to skill extraction as well. |
| NFR-6 | Quality | 90% test coverage on changed lines. Tests make no live network calls. |

## 8. Interfaces and data

- Greenhouse: `GET boards-api.greenhouse.io/v1/boards/{name}/jobs?content=true`
- Lever: `GET api.lever.co/v0/postings/{name}?mode=json`
- Ashby: `GET api.ashbyhq.com/posting-api/job-board/{name}?includeCompensation=true`
- No table changes. Source outcomes are kept in the existing `market.agent_state` JSON.
- No public API contract changes.

## 9. Edge cases and failure modes

- One company listed on two platforms, such as Helsing: existing deduplication must merge them.
- Old rows keep their old IDs, so refreshing must also match on `dedup_hash` (FR-6).
- "Cambridge" can be in Massachusetts and "London" in Ontario: country data wins over city names.
- The first correct run will raise job counts sharply. This is a measurement change, not hiring growth, and trend views must not present it as growth.

## 10. Assumptions

- A1: This is a personal learning project, so Adzuna stays on. Its terms allow personal research but ask for a commercial licence to publish counts or average salaries, and the site is public. The owner accepts that open question; FR-12 makes it quick to switch off.
- A2: CWJobs, Totaljobs, CV-Library, Guardian and recruiter collection continues, by the owner's decision. CV-Library's `robots.txt` disallows the query-style search URL we use; Phase 4 deals with this.
- A3: Railway runs the backend repo's `worker.py`. To be confirmed.
- A4: The staged images are the full-size originals of website artwork. They stay out of these commits, untouched.

## 11. Open questions

- Q1: What is the live backend address? It is needed for the before-and-after check, not for the code.

## 12. Rollout and rollback

1. Record job counts per source from the live API before release.
2. Compare old and new models on a small fixed set of skill-extraction and career-summary cases. Release the models only if results are no worse.
3. Release collection and models as separate commits, so each can be reverted alone.
4. Update the package pin in `marketforge-backend`, then run one ingest and compare the counts.

Rollback: revert the commit and restore the previous pin. Models can also be changed with `FAST_MODEL` and `DEEP_MODEL`. Going back to 2.5 is not an option, because those models no longer answer.

## 13. Traceability

| Requirement | Acceptance criteria | Planned tests | Status |
|---|---|---|---|
| FR-1 to FR-5, FR-11 | AC-1 to AC-5, AC-11 | `tests/test_connectors/test_ats_direct.py` | Tests pass on CI |
| FR-6, FR-7 | AC-6, AC-7 | `tests/test_graphs/test_data_collection_persistence.py` | Tests pass on CI |
| FR-8 to FR-10, FR-12 | AC-8 to AC-10, AC-12 | `tests/test_graphs/test_source_health.py` | Tests pass on CI |
| FR-13 to FR-17 | AC-13 to AC-16 | `tests/test_llm/test_factory.py` | Tests pass on CI |
