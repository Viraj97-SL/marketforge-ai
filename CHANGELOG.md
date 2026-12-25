# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- Every API route has a declared rate limit and access rule in `marketforge.web.policy`, and a test fails for a route without one. Limits are settings (`API_RATE_*`). New limits: jobs 60 a minute, health 60 a minute, metrics 10 a minute, career analysis 20 a day. (SPEC-005)
- `X-Request-ID` on every API reply, and the same ID in the logs. (SPEC-005)
- `IP_HASH_KEY` and the `API_*` settings described in the README. (SPEC-005)
- Bounded page fetcher for company websites: public hosts only, at most 5 redirects, 5 MB and 30 seconds per page, and one request per host every 2 seconds. The careers-page crawler and the funding-news agent use it. (SPEC-003)
- Workable job boards, starting with Luminance, and Cleo's second board on Ashby. (SPEC-003)
- Recruitee, Teamtailor, Personio and SmartRecruiters job boards, with Wise, Version 1, Experian and Ubisoft on SmartRecruiters. (SPEC-003)
- `market.company_boards` table. It is filled from the list in the code, and a board can be added or paused there without a release. (SPEC-003)
- `market.jobs.found_by`: how each new job was found (`feed`, `page_data` or `ai_recipe`). Jobs stored earlier stay empty. (SPEC-003)
- CI fails on new lint findings, known vulnerabilities, secrets in the Git history and, for a list of modules, type errors. Known findings are recorded in `scripts/ci/`. Dependabot opens grouped updates every week. (SPEC-002)
- Daily spending limit for AI calls made by the API (`API_LLM_DAILY_BUDGET_USD`, default $1) and a time limit per call (`API_LLM_DEADLINE_S`, default 30 seconds). When either is reached, visitors get the standard advice. (SPEC-005)
- One outcome per job source and run (`ok`, `empty`, `partial`, `blocked`, `failed`, `off`) with a reason, and an alert row when a source falls sharply. (SPEC-001)
- 44 more company boards; all 61 in the list were checked against the live APIs on 2026-12-24. (SPEC-001)
- `ADZUNA_ENABLED` setting. (SPEC-001)
- Model check in `docs/evals/`. (SPEC-001)

### Changed
- API errors have one form: `detail` (a fixed message), `code` and `request_id`. Rate-limit replies are JSON and have `Retry-After`. (SPEC-005)
- `POST /career/analyse` allows 5 requests a minute instead of 10. (SPEC-005)
- CV files are limited to 20 pages and are read in a separate process, with at most 15 seconds and 512 MB. The CV rate limit is applied before the upload is read. (SPEC-005)
- API filters accept only listed values where a list exists, and other text has a length limit. `page` goes up to 500. API queries on PostgreSQL stop after 5 seconds. (SPEC-005)
- `/metrics` answers 404 unless `METRICS_TOKEN` is set and sent. `/openapi.json` is off in production. (SPEC-005)
- The health result is reused for 10 seconds. (SPEC-005)
- LangSmith tracing is always off in the API process. (SPEC-005)
- Career and CV replies, and all errors, are sent with `Cache-Control: no-store`. (SPEC-005)
- The security log stores keyed hashes instead of client addresses and keeps rows for 30 days. Addresses already stored are hashed when the API starts. (SPEC-005)
- API and CV logs hold the type of an error, not its message. Log redaction also covers `app_id` and `app_key`. (SPEC-005)
- Model replies for skills, paper summaries and quality checks must match a schema. Other replies are discarded and not cached, and a quality check without a usable answer counts as failed. (SPEC-005)
- Adverts are stored as visible text: hidden page elements, comments and invisible characters are left out. (SPEC-005)
- The Docker image runs as a non-root user, its base image is pinned by digest, and a failed model download or bootstrap fails the build. (SPEC-005)
- A company whose job board we read is no longer crawled as well. The crawl list goes from 35 pages to 4: 29 companies have a board, and the pages of Conjecture and Humanloop are gone. (SPEC-003)
- CI no longer uploads coverage to Codecov, which always failed. The job summary shows the total and what it leaves out. (SPEC-002)
- `POST /career/analyse` accepts only `junior`, `mid`, `senior` or `lead` as `experience_level`, and skills of up to 100 characters. Request bodies are limited to 64 KB, or 6 MB for CV uploads. (SPEC-005)
- API summaries use low thinking and have an output limit. (SPEC-005)
- Gemini models: `gemini-3.5-flash-lite` for fast work and `gemini-3.8-flash` for deep work. All clients come from one factory with cost tracking. (SPEC-001)
- The cost cap per run now covers skill extraction. Jobs left over wait for the next run. (SPEC-001)
- Company jobs are kept only when their title is an AI, ML or data role and the source gives a UK location. (SPEC-001)
- Differently titled vacancies on one company board are no longer merged as near-duplicates. (SPEC-001)
- CI runs the connector tests, and the persistence tests on PostgreSQL. (SPEC-001)

### Fixed
- `scripts/bootstrap.py` fills the skill taxonomy on PostgreSQL, where it inserted nothing, and exits with 1 when the database or the taxonomy is not ready. (SPEC-005)
- The quality check of model outputs runs again; its prompt could not be built. (SPEC-005)
- Jobs outside the UK are no longer collected from Reed and other UK boards, and ones stored earlier are left out of the job list and city counts. (SPEC-004)
- City counts read UK postcodes and London districts (`EC1N2NS` is London, `G21AL` is Glasgow), and no longer show regions as cities. `/market/cities` also returns `jobs_with_city`. (SPEC-004)
- A job board that has moved and answers with a redirect is reported as failed, not as a good request. (SPEC-003)
- Places such as "New South Wales" and "New England" are no longer taken for the UK. (SPEC-003)
- Career and CV summaries describe the match score as text similarity out of 100, not as a percentage of job postings. A CV report without job data no longer uses a placeholder score. (SPEC-005)
- One slow AI call or CV upload no longer holds up other requests. (SPEC-005)
- 90-day plan steps that begin with a number keep it. (SPEC-005)
- Career summaries no longer quote a match score when there are no postings to compare. (SPEC-005)
- AI features work again: `gemini-2.5-flash` and `gemini-2.5-pro` now answer "model not found". (SPEC-001)
- Greenhouse and Ashby were called at the wrong addresses, and most Lever and Greenhouse company names did not exist. (SPEC-001)
- Jobs seen again are refreshed in the pipeline production runs, so live jobs no longer drop out of weekly figures. (SPEC-001)
- A job whose save fails is tried again next run instead of being skipped for 30 days. (SPEC-001)
- Job IDs no longer change on every restart. (SPEC-001)
- Sources are paused and retried after repeated empty runs, not disabled for good. (SPEC-001)
- Career pages no longer label every job "UK". (SPEC-001)
- Salaries in other currencies are no longer shown as pounds in the jobs list, or used as pounds in CV gap advice and the salary model. (SPEC-001)

### Removed
- `sponsorship_rate` in the `sector_fit` part of `POST /career/analyse`. The values were fixed estimates, not measurements. (SPEC-005)
- Unused `google-generativeai` package. (SPEC-001)

### Security
- XML job feeds that declare a DTD are refused, so they cannot read local files or expand entities. (SPEC-003)
- Job links that are not `http` or `https` are dropped before storage. (SPEC-001)
- Adzuna errors are logged by type only, because their text can include the API key. (SPEC-001)
