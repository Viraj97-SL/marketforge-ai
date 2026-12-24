# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- One outcome per job source and run (`ok`, `empty`, `partial`, `blocked`, `failed`, `off`) with a reason, and an alert row when a source falls sharply. (SPEC-001)
- 44 more company boards; all 61 in the list were checked against the live APIs on 2026-12-24. (SPEC-001)
- `ADZUNA_ENABLED` setting. (SPEC-001)
- Model check in `docs/evals/`. (SPEC-001)

### Changed
- Gemini models: `gemini-3.5-flash-lite` for fast work and `gemini-3.8-flash` for deep work. All clients come from one factory with cost tracking. (SPEC-001)
- The cost cap per run now covers skill extraction. Jobs left over wait for the next run. (SPEC-001)
- Company jobs are kept only when their title is an AI, ML or data role and the source gives a UK location. (SPEC-001)
- Differently titled vacancies on one company board are no longer merged as near-duplicates. (SPEC-001)
- CI runs the connector tests, and the persistence tests on PostgreSQL. (SPEC-001)

### Fixed
- AI features work again: `gemini-2.5-flash` and `gemini-2.5-pro` now answer "model not found". (SPEC-001)
- Greenhouse and Ashby were called at the wrong addresses, and most Lever and Greenhouse company names did not exist. (SPEC-001)
- Jobs seen again are refreshed in the pipeline production runs, so live jobs no longer drop out of weekly figures. (SPEC-001)
- A job whose save fails is tried again next run instead of being skipped for 30 days. (SPEC-001)
- Job IDs no longer change on every restart. (SPEC-001)
- Sources are paused and retried after repeated empty runs, not disabled for good. (SPEC-001)
- Career pages no longer label every job "UK". (SPEC-001)
- Salaries in other currencies are no longer shown as pounds in the jobs list, or used as pounds in CV gap advice and the salary model. (SPEC-001)

### Removed
- Unused `google-generativeai` package. (SPEC-001)

### Security
- Job links that are not `http` or `https` are dropped before storage. (SPEC-001)
- Adzuna errors are logged by type only, because their text can include the API key. (SPEC-001)
