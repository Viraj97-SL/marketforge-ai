# Learnings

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
