# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added
- AI-assisted scraper for company careers pages without a job feed, off by default. A model writes a small recipe of CSS selectors once, and ordinary code reads the jobs with it. A job that cannot be found on the page goes to `market.quarantined_jobs`. Settings: `AI_SCRAPER_ENABLED`, `AI_SCRAPER_REPORT_ONLY` (on by default) and `AI_SCRAPER_RUN_CAP_USD` ($0.50). (SPEC-003)
- `needs_browser` outcome for pages whose jobs are loaded by JavaScript, so that they are not reported as empty. `find_boards` counts them. (SPEC-003)
- Job-board finder. It reads a company's website, detects a supported job system, and accepts the board only when its feed answers and the company name matches. Doubtful matches wait as `pending` in `market.company_boards`. Startups from funding news go through it. `BOARD_FINDER_ENABLED=false` switches it off. (SPEC-003)
- A board that is gone (404) on at least 4 checks over 14 days is marked `lost`, and the finder looks for a new one. Other errors, such as 503, do not count. (SPEC-003)
- Command to look up a list of companies: `python -m marketforge.agents.data_collection.find_boards`. It stores nothing without `--save`. (SPEC-003)
- The finder obeys `robots.txt`. A refusal is reported as `blocked`. Existing sources are unchanged. (SPEC-003)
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
