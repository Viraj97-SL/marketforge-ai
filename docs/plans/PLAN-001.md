# PLAN-001: Repair job collection and update LLM models

| Field | Value |
|---|---|
| Status | Approved 2026-12-24 |
| Spec | [SPEC-001](../specs/SPEC-001-repair-collection-and-models.md) (approved 2026-12-24) |
| Branch | `feat/SPEC-001-repair-collection` |
| Decision record | [ADR-0001](../adr/0001-gemini-model-choice.md) |

## Facts that shape this plan

- Railway loads `marketforge` from the **pinned package**, not from the backend's copied files. The pinned package has `__init__.py`; the copies do not, so Python skips them (tested with a small reproduction, not on Railway itself). Releasing means updating the pin.
- The two `worker.py` files differ on purpose. The core version must not be copied over the backend's.
- There are 13 places that build a Gemini client: 9 in `src`, 2 in `api/main.py`, 1 in `scripts` and 1 in the unused Airflow DAG. Only 2 agents attach cost tracking.
- This machine has no Python 3.11 test environment. Task 0 creates one.

## Affected modules

- New: `src/marketforge/llm/factory.py`, `src/marketforge/connectors/ats/` (one small parser per platform, plus the company list), `src/marketforge/connectors/uk_location.py`, `src/marketforge/agents/data_collection/source_health.py`
- Changed: `additional_agents.py`, `funding_news_agent.py`, `recruiter_agent.py`, `specialist_boards_agent.py`, `lead_agent.py`, `dedup_agent.py`, `graphs/data_collection.py`, `memory/postgres.py`, `config/settings.py`, `utils/cost_tracker.py`, `nlp/taxonomy.py`, `api/main.py`, and the other LLM call sites
- Frontend: Adzuna label on job cards, and a note on trend charts at the date of the fix
- Database tables and public API responses: no changes
- New dependencies: none. Removed: `google-generativeai`

## Tasks

### Setup
- [ ] **T0. Baseline.** Create a Python 3.11 environment, run the current tests and save the result. Fix the 2 failing salary tests by giving them test data, without weakening them.

### Release A: models
- [ ] **T1. Shared Gemini factory** (FR-13, FR-14, FR-15). One function builds the client with no `temperature`, and one reads text from either response shape. Tests: AC-13, AC-14.
- [ ] **T2. Cost tracking** (FR-14, FR-16, NFR-5). Read token counts from the response, use dated prices, and apply the run's cost cap to skill extraction. Tests: AC-15.
- [ ] **T3. Move every call site to the factory** (FR-13, FR-17). Remove the old package. A test fails if any code builds a Gemini client directly. Tests: AC-13, AC-16.
- [ ] **T4. Compare models.** A fixed set of about 20 skill-extraction and 5 career-summary cases, saved in `docs/evals/`. Uses your Gemini key with invented profiles, never real CVs. **If results are worse, I stop and show you.**

### Release B: collection
- [ ] **T5. Correct URLs and parsers** (FR-1, FR-3, FR-11). Greenhouse, Lever and Ashby, with stable IDs, real location, salary, currency, date and work model. Replace `hash()` in the other agents too. Tests: AC-1, AC-3, AC-11.
- [ ] **T6. Verified company list** (FR-2). Find the right platform and name for each company we lost, and drop those with no public board. Tests: AC-2.
- [ ] **T7. UK and title checks** (FR-4, FR-5). Include awkward cases: "Cambridge, MA", "London, Ontario", "Remote - EMEA", several locations in one advert, and "Account Executive, Machine Learning". Tests: AC-4, AC-5.
- [ ] **T8. Refresh jobs seen again** (FR-6, FR-7). In the pipeline production runs, matching old and new IDs. Mark as seen only after saving. Tested on SQLite and PostgreSQL. Tests: AC-6, AC-7.
- [ ] **T9. Source health** (FR-8, FR-9, FR-10). Outcomes, timed retry, and alerts for sharp drops. Old "disabled" entries are retried on the first run. Tests: AC-8, AC-9, AC-10.
- [ ] **T10. Adzuna switch and label** (FR-12), plus the trend-chart note. Tests: AC-12.

### Finish
- [ ] **T11. Review and release.** Code and security review, full tests, changelog, `LEARNINGS.md`, and a correction to `CLAUDE.md` about the copied files. Then release A, check it, and release B.

## Test plan

- Tests are written first and seen failing. Platform tests use small recorded responses; none call the network.
- Before release, one live read-only collection runs into a throwaway local database, to compare real counts with the 2026-12-24 check.
- The full test suite runs before each release. Changed lines need 90% coverage.

## Risks

- **Counts jump and look like growth.** The trend note in T10 explains it, and the before-and-after counts are recorded.
- **More jobs means more LLM calls.** The cost cap now covers extraction. Jobs left over when it is reached stay queued for the next run.
- **Double-counting old rows.** T8 tests this with an old-style ID already in the database.
- **Title check too strict.** I will list the borderline titles from the live run so the rules can be tuned on real data.
- **Pinned package might not be what Railway loads.** T11 confirms it from the deployed service before release B.

## Rollback

Each release is its own set of commits and its own pin. To undo one, restore the previous pin (`3f448cb`) in the backend's `requirements.txt` and push. No database changes need reversing.

## Threat model impact

No new outside services. The three company APIs were already in use. Company names are checked against an allowed pattern before going into a URL. The full threat model comes in Phase 4.

## What approval covers

All tasks through to release, including pushing the three repos, following the workflow in `CLAUDE.md`. I will stop early only if the model comparison is worse, or if something would change this plan. The 33 staged images are left out of every commit.
