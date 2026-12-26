# Learnings

## 2026-12-25: A setting is always text when it comes from the environment (SPEC-004)
**Assumed:** `Literal[1, 2]` is a safe type for `POSTINGS_METHOD`.
**Actually:** the environment gives `"1"`, which is not in the list, so setting even the default would have stopped every service at startup.
**Now:** it is an `int` with limits, and the test sets it through the environment.

## 2026-12-25: To prove that nothing changed, record it before the change (SPEC-004)
**Assumed:** tests of the new code would show that published figures stay the same.
**Actually:** they only show what the new code does. The proof is a file written by the old code, with messy pay in it, that the new code must reproduce.
**Now:** `tests/test_memory/published_before.json`. Do not regenerate it to make a test pass.

## 2026-12-24: "No jobs" and "could not look" must never look the same (SPEC-001)
**Assumed:** a source returning zero jobs had no vacancies.
**Actually:** Greenhouse and Ashby were called at addresses that answer 404 and 401, and 28 of 49 company names never existed. `except: return []` hid all of it, and a rule then disabled sources that looked empty.
**Now:** every request is recorded, and each source reports an outcome with a reason.

## 2026-12-24: The backend's copied files are not what runs (SPEC-001)
**Assumed:** `marketforge-backend/src/marketforge/` was live because `PYTHONPATH` lists it first.
**Actually:** those folders have no `__init__.py`, so Python treats them as a namespace package and prefers the installed one. Only the version pin matters.
**Now:** documented in `CLAUDE.md`.

## 2026-12-24: Fixing one of two pipelines fixes neither (SPEC-001)
**Assumed:** the `scraped_at` refresh was in production, since the known-issues list said so.
**Actually:** it was in `lead_agent.py`; production runs `graphs/data_collection.py`.
**Now:** both call the same `save_collection()`, and the tests go through the graph.

## 2026-12-24: Python's hash() is not an ID (SPEC-001)
**Assumed:** `hash(url)` gives the same number each time.
**Actually:** it is salted per process, so every worker restart gave every scraped job a new ID.
**Now:** IDs use SHA-256.

## 2026-12-24: A new data source changes what old queries mean (SPEC-001)
**Assumed:** salary queries were safe, because the dashboard ones filter for pounds.
**Actually:** the CV gap analyser and the salary model did not. Company boards bring dollar salaries, which they would have read as pounds.
**Now:** all three queries filter by currency, with tests that add dollar jobs.

## 2026-12-24: A green security scan that cannot fail (SPEC-001)
**Assumed:** the CI "Security Scan" job checks our dependencies.
**Actually:** its command ends in `|| true`, so it always passes. Running pip-audit by hand found known problems in chromadb, lightgbm, orjson and pillow.
**Now:** not fixed yet. It belongs to the security phase.

## 2026-12-25: A schedule in the code is not a schedule that runs (SPEC-006)
**Assumed:** the worker ran the Monday analysis, Sunday retrain and monthly statistics, because `worker.py` schedules them.
**Actually:** Railway starts it with `--run-now ingest` and it exits, so its scheduler never starts. Nothing reported jobs that did not happen.
**Now:** a table of due times is compared with recorded runs, and a check outside Railway watches the age of the data.

## 2026-12-25: "Seen this week" destroys "seen last week" (SPEC-007)
**Assumed:** `scraped_at` can count the adverts of any past week.
**Actually:** each run moves it to now for every advert still online. Last week was always almost empty, so the site showed Python and SQL as rising and nothing as declining.
**Now:** trends use `job_weeks`, which keeps every week an advert was seen, and compare shares instead of counts.

## 2026-12-25: JSONB does not keep key order (SPEC-007)
**Assumed:** `top_skills` comes back in the order it was saved, largest first.
**Actually:** PostgreSQL orders the keys itself. SQLite, used in most tests, keeps them, so the tests passed.
**Now:** every reader that takes "the first ten" goes through `memory.ranking.ranked()`.

## 2026-12-26: A rule in one of two collection paths is a rule in none (SPEC-004)
**Assumed:** jobs abroad were dropped at collection, because `DataCollectionLeadAgent` drops them and a test proves it.
**Actually:** production runs `agents/graphs/data_collection.py`, a second version of the same flow without the rule. Wellfound also stored every job as "UK", so no reader could tell.
**Now:** both use `data_collection/gate.py`, and the test runs the graph's own step.

## 2026-12-26: Settings in a file can expire (SPEC-002)
**Assumed:** `railway.toml` would keep the health check and restart rules for good.
**Actually:** Railway stops reading it on 2027-01-01, does not copy its values, and locks the dashboard fields while the file exists.
**Now:** the file is gone and the values are in the dashboard. The backend README lists them.
