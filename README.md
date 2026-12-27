# MarketForge AI — Core Intelligence Package

**UK AI/ML Job Market Intelligence Platform · 9-Department Autonomous Agent System**

[![CI](https://github.com/viraj97-sl/marketforge-ai/actions/workflows/ci.yml/badge.svg)](https://github.com/viraj97-sl/marketforge-ai/actions)
![Python 3.11](https://img.shields.io/badge/python-3.11-blue)
![LangGraph](https://img.shields.io/badge/LangGraph-1.3-green)
![PostgreSQL 18](https://img.shields.io/badge/PostgreSQL-18-blue)
![Redis](https://img.shields.io/badge/Redis-cache-red)
![Gemini 3](https://img.shields.io/badge/Gemini-3.x-orange)
![LangSmith](https://img.shields.io/badge/LangSmith-traced-purple)

> Live at **[www.marketforge.digital](https://www.marketforge.digital)**

![The Overview page: headline, live figures and a video of London at dawn](https://raw.githubusercontent.com/Viraj97-SL/marketforge-frontend/master/docs/screenshots/overview.jpg)

---

## What Is This?

MarketForge AI is a production-grade AI system that continuously monitors the **UK AI/ML job market** — scraping, extracting, analysing, and surfacing intelligence that job-seekers, hiring managers, and researchers actually use.

It is **not** a job board or a CV-matching app. It is a market intelligence engine: automated data collection from job sites and 117 company job boards, 3-gate NLP skill extraction, statistical market analysis with parallel LangGraph agents, and a natural-language career advisor — all running on a sub-$5/month infrastructure budget.

### Core Capabilities

| Feature | Detail |
|---|---|
| **Job ingestion** | Adzuna, Reed, Wellfound, recruiter and specialist sites, and 117 company boards on Ashby, Greenhouse, Lever, SmartRecruiters, Teamtailor, Workable and Recruitee, with MinHash LSH dedup |
| **3-gate NLP extraction** | flashtext taxonomy → spaCy NER → Gemini Flash fallback — 201 canonical skills + 384 aliases |
| **Market snapshots** | Weekly skill demand rankings, salary p25/p50/p75, sponsorship rates, city distribution |
| **Career gap advisor** | Skills input → SBERT semantic similarity vs live job embeddings → Gemini 3.8 Flash narrative + 90-day action plan |
| **CV analyser** | Upload PDF/DOCX → deterministic 5-dimension ATS score (A+→D) + ML-ranked skill gap plan — zero data retained, GDPR-compliant |
| **Research page** | Recent arXiv papers on topics that UK adverts name, with a one-sentence AI summary. No forecasts |
| **Market data in Claude** | MCP server at `/mcp` with seven read-only tools, and a [plugin](claude-plugin/README.md) |
| **Monitoring** | Telegram messages for runs, failures and silent problems. No email |
| **LLM evaluation** | Labelled cases, 95% intervals and floors in CI ([report](docs/evals/REPORT.md)) |
| **Tracing** | Pipeline runs can be traced in LangSmith. Always off in the API |

### What It Looks Like

Taken from the live site on 27 December 2026. More in the [frontend README](https://github.com/Viraj97-SL/marketforge-frontend#screenshots).

| Market: what adverts pay | Market: entry-level adverts |
|---|---|
| ![Dots stacked by salary, with the median at £75,000](https://raw.githubusercontent.com/Viraj97-SL/marketforge-frontend/master/docs/screenshots/market-pay.jpg) | ![Dots grouped by seniority, with 20 at entry level](https://raw.githubusercontent.com/Viraj97-SL/marketforge-frontend/master/docs/screenshots/market-first-jobs.jpg) |
| **Skills: which skills appear together** | **Salary: spread of stated pay** |
| ![Matrix of skills that appear in the same adverts](https://raw.githubusercontent.com/Viraj97-SL/marketforge-frontend/master/docs/screenshots/skills.jpg) | ![Salary histogram and the 26-week median](https://raw.githubusercontent.com/Viraj97-SL/marketforge-frontend/master/docs/screenshots/salary.jpg) |

---

## Recent Updates

### 2026-12-27 — New look for the dashboard

- The Overview page has new photos, videos and scroll movement, and the Market page has a dot story written from live figures. Details are in the [frontend README](https://github.com/Viraj97-SL/marketforge-frontend#recent-updates).

### 2026-12-26 — Maintenance release

Reliable collection, tighter security, monitoring, measured LLM quality, and market data inside Claude. Every change is in the [changelog](CHANGELOG.md).

- **Job finding**: 117 company boards on seven job systems, each checked live. A board finder looks for new ones. Every source reports what happened, and a blocked site is no longer mistaken for an empty one.
- **Trustworthy postings**: only single UK adverts are collected and shown. Pay appears only when it can be a year's pay. Each job records its sources, the weeks it was seen and the basis of its pay.
- **Honest figures**: no guessed skills and no made-up fallbacks. Rising and declining skills stay empty until two weeks can be compared fairly, which is from 18 January 2027.
- **Security**: a declared limit for every API route, a daily AI budget, limits on CV files, a non-root image from a hashed lockfile, and CI checks for secrets and known vulnerabilities.
- **Monitoring**: Telegram messages for each run, for failures and for silent problems, plus a check from outside Railway.
- **LLM evaluation**: labelled cases with 95% intervals, prompt-injection tests and a weekly live run. See the [report](docs/evals/REPORT.md).
- **Claude**: an MCP server with seven read-only tools, a [public plugin](claude-plugin/README.md), and a page of recent research papers.
- **Models**: Gemini 3.5 Flash-Lite for fast work and Gemini 3.8 Flash for deep work.

### 2026-09-03 — Data integrity: relevance gate, salary validation, deeper extraction

- **AI/ML relevance gate**: `is_ai_ml_relevant()` in `nlp/taxonomy.py`, applied in both the DeepAgent (`DataCollectionLeadAgent`) and LangGraph (`agents/graphs/data_collection.py`) ingestion paths — rejects generic/irrelevant postings (electrical engineers, clerks, drivers, etc.) before they reach `market.jobs`. Includes a standalone `\b(?:AI|ML|LLM|NLP|GPT)\b` word-boundary check so bare-word titles like "AI Architect" aren't false-rejected.
- **Salary integrity fix**: day/hourly-rate postings (e.g. "£400 per day") were being misread as annual salaries via a `<1000 → ×1000` k-shorthand heuristic — fabricating six-figure salaries. `extract_salary()` now detects rate markers first and skips those postings instead of guessing.
- **Currency detection**: `detect_salary_currency()` stops non-GBP listings from silently polluting GBP aggregates. `SalaryIntelligenceAgent` now filters `salary_currency = 'GBP'` and applies real IQR outlier trimming (`Q1 − 1.5·IQR` / `Q3 + 1.5·IQR`) on top of the existing absolute bounds, with a `MIN_SAMPLE_SIZE = 10` floor.
- **Deeper skill extraction**: Gate 2 (spaCy) input cap raised from 5,000 to 20,000 characters and its "experience with X" pattern widened to 1–3 token phrases, so multi-word skills (e.g. "Apache Spark") and skills mentioned deep in long postings aren't missed. The `_ROLE_IMPLIED` hardcoded fallback in `worker.py` now only fires for genuinely short descriptions, not whenever all 3 gates found nothing on a long posting.
- **Production cleanup**: removed 871 pre-relevance-gate irrelevant job rows, corrected 13 mis-flagged salary currencies, regenerated the weekly snapshot, flushed the Redis dashboard cache.
- **Deploy fix**: `marketforge-backend/pyproject.toml` had a stale duplicate `marketforge-ai` git pin (pointing at a renamed branch) that failed every Railway build at `pip install -e .`, silently leaving production on a stale build. Removed the redundant declaration — `requirements.txt`'s commit-hash pin is now the single source.

### 2026-09-02 — Real external data + graduate-reality market story

- **4 new research agents** pulling real public UK government data, orchestrated by `ExternalStatsLeadAgent`: ONS vacancy trend (`ons_vacancy_agent.py`), Home Office sponsor register verification (`sponsor_register_agent.py`), ONS ASHE salary benchmarks (`ashe_salary_agent.py`), DfE graduate outcomes (`grad_outcomes_agent.py`).
- New tables: `market.external_ons_vacancies`, `external_sponsor_matches`, `external_ashe_salary`, `external_grad_employment`, `external_grad_headcount`.
- Fixed the ASHE agent grabbing the wrong workbook out of the ONS zip archive (was silently storing "hours worked" figures as annual salaries); corrected and verified real values (P25 £41,141 / Median £55,587 / P75 £75,077).
- Rebuilt the `/market` page as a genuine 5-act scrollytelling narrative (hiring pipeline, entry-level skill shift, skill-floor heatmap, who-opens-the-door donut, pay-reality gap plot), replacing an earlier version that just reskinned the same 4 datasets into different chart shapes.
- Replaced the hand-drawn UK map with one built from a real traced coastline (Wikimedia Commons public-domain data), data-driven from live city counts.
- Fixed a CSS conflict where `overflow-hidden` (for rounded corners) was silently breaking `position: sticky` scroll panels; switched to `clip-path: inset(0 round 1rem)`.

---

## Repositories

| Repo | Role | Deployed on |
|---|---|---|
| **`marketforge-ai`** ← you are here | Core package: all 9 agents, LangGraph graphs, ML/NLP pipelines, CV analyser | Installed as git package into backend |
| [`marketforge-backend`](https://github.com/Viraj97-SL/marketforge-backend) | FastAPI REST API + APScheduler pipeline worker | Railway |
| [`marketforge-frontend`](https://github.com/Viraj97-SL/marketforge-frontend) | Next.js 16 dashboard | Vercel |

All agent intelligence lives here. The backend and frontend consume this package — no agent code is duplicated across repos. Production runs the commit pinned in the backend's `requirements.txt`.

---

## Full Data Flow

```
┌─────────────────────────────────────────────────────────────────────┐
│  INGESTION  (Tue + Thu 07:00 UTC)                                   │
│                                                                     │
│  Adzuna · Reed · Wellfound · 117 company boards · recruiter and     │
│  specialist sites                                                   │
│       ↓                                                             │
│  gate.py: single adverts for UK jobs only                           │
│       ↓                                                             │
│  DeduplicationCoordinatorAgent                                      │
│    ├── exact hash dedup  (SHA-256[:16] of title+company+location)   │
│    ├── MinHash LSH       (near-duplicate detection)                 │
│    └── SBERT cross-run similarity                                   │
│       ↓                                                             │
│  persistence.py                                                     │
│    ├── jobs seen again: refresh scraped_at                          │
│    ├── new jobs: upsert, then mark as seen                          │
│    └── record the source, the week and the pay basis                │
│       ↓                                                             │
│  market.jobs  (PostgreSQL)                                          │
└─────────────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────────────┐
│  NLP EXTRACTION  (worker.py job_ingest)                             │
│                                                                     │
│  Gate 1 — flashtext taxonomy    ~85–90%  zero cost, O(n) Aho-Corasick│
│  Gate 2 — spaCy NER             ~8–12%  fast, catches novel entities │
│  Gate 3 — Gemini Flash fallback ~2–5%   ~$0.002/job, highest recall │
│  Only skills that the advert names are stored                       │
│       ↓                                                             │
│  market.job_skills  (PostgreSQL)                                    │
└─────────────────────────────────────────────────────────────────────┘
              ↓
┌─────────────────────────────────────────────────────────────────────┐
│  MARKET ANALYSIS  (LangGraph Dept 3 — 7 parallel nodes)             │
│                                                                     │
│  skill_demand ─┐                                                    │
│  salary_intel ─┤                                                    │
│  sponsorship  ─┤                                                    │
│  velocity     ─┼──→ compile_snapshot fan-in                         │
│  cooccurrence ─┤                                                    │
│  geo_dist     ─┤                                                    │
│  techstack    ─┘                                                    │
│       ↓                                                             │
│  market.weekly_snapshots  (PostgreSQL)                              │
└─────────────────────────────────────────────────────────────────────┘
              ↓
  FastAPI /api/v1/market/snapshot  →  Next.js dashboard
```

---

## Nine-Department Agent Architecture

Every department is a compiled LangGraph `StateGraph`. Every agent follows the **DeepAgent** lifecycle:

```
Plan() → Execute() → Reflect() → Output()
```

All agent methods are `async`. Graphs use `MemorySaver` (pipeline runs are stateless; avoids msgpack serialization overhead from PostgreSQL checkpointer).

```
  MASTER PIPELINE
  ───────────────
  dept1_data_collection  ──►  dept7_qa_post_ingestion
        │ (qa_pass)                   │
        ▼                             │
  dept3_market_analysis               │
        │                             │
        ▼                             │
  dept4_research_intelligence         │
        │                             │
        ▼                             │
  dept5_content_studio                │
        │                             │
        ▼                             ▼
  dept7_qa_pre_dispatch  ◄────────────┘
        │
        ▼
  finalize_pipeline  ──►  END
```

| # | Department | Lead Agent | Graph Pattern | Key Responsibility |
|---|---|---|---|---|
| 1 | Data Collection | `DataCollectionLeadAgent` | `Send` API — 8 scrapers in parallel | Ingest job sites and company boards, dedup, upsert |
| 2 | ML Engineering | `MLEngineerLeadAgent` | Conditional drift → retrain or evaluate | PSI drift gate, model registry, feature engineering |
| 3 | Market Analysis | `MarketAnalystLeadAgent` | 7 analyst nodes in parallel → fan-in | Skill demand index, salary benchmarks, sponsorship rates |
| 4 | Research Intelligence | `ResearchLeadAgent` | `arxiv_monitor` + `emerging_signal` → merge | arXiv monitoring, emerging-skill signal detection |
| 5 | Content Studio | `ContentLeadAgent` | Linear: load → generate → write → self_review | Market briefing (not scheduled in production) |
| 6 | User Insights | `UserInsightsLeadAgent` | Security gate → parse → gaps → sector_fit → narrative | Personalised career gap analysis |
| 7 | QA & Testing | `QALeadAgent` | 3 parallel health checks → merge → conditional report | Data integrity, LLM output validation, model drift |
| 8 | Security | `SecurityLeadAgent` | Linear, no checkpointer | Input sanitisation, PII scrubbing, prompt-injection defence |
| 9 | Ops & Observability | `OpsLeadAgent` | 3 parallel health nodes → merge → dispatch | Cost tracking, pipeline health, alert dispatch |

---

## CV Analyser — Technical Detail

The CV analyser is a pure in-memory pipeline. No file, extracted text, or PII ever touches the database.

```
Upload (PDF / DOCX ≤ 5 MB)
        ↓
 Security scan
   ├── Magic-bytes file type verification (not extension-based)
   ├── PDF JavaScript execution detection
   └── AV signature scanning
        ↓
 Parser
   ├── PDF: pdfplumber (layout-aware) → pypdf fallback
   └── DOCX: python-docx paragraph extraction
        ↓
 GDPR layer
   ├── Explicit consent gate (403 if consent=false)
   ├── PII scrub: email · UK phone · NI number · postcode · DOB · street address
   ├── Anonymous session token (secrets.token_hex — no PII)
   └── Original bytes discarded immediately after parse
        ↓
 ATS Scorer  (deterministic, no LLM — fast and auditable)
   ├── keyword_match   35%  — CV skills vs top market demand for target role
   ├── structure       20%  — section presence, action verbs, quantified bullets
   ├── readability     15%  — Flesch-Kincaid grade level (target 10–14)
   ├── completeness    20%  — required fields, date ranges, contact info
   └── format_safety   10%  — ATS-hostile elements (tables, images, page count)
        ↓
 Grade: A+ ≥90 · A ≥80 · B ≥70 · C ≥60 · D <60
        ↓
 Gap Analyser  (ML-ranked, demand × salary × recency scoring)
   ├── short_term bucket: quick-win certifications (0–3 months)
   ├── mid_term bucket:   portfolio projects (3–12 months)
   └── long_term bucket:  deep specialisation (12+ months)
        ↓
 LLM Gap Plan  (Gemini 3.5 Flash-Lite — seeded with ML-ranked buckets, never raw CV text)
        ↓
 Output guardrails  →  CVAnalysisReport (data_retained=False guaranteed)
```

---

## Tech Stack

| Layer | Technology | Version |
|---|---|---|
| Agent orchestration | **LangGraph** | 1.3 |
| Graph state | `MemorySaver` | — |
| LLM — deep analysis | **Gemini 3.8 Flash** | — |
| LLM — fast extraction | **Gemini 3.5 Flash-Lite** | — |
| Embeddings | **sentence-transformers MiniLM-L6-v2** | 6.x |
| Keyword NLP | **flashtext** | 2.7 |
| NER NLP | **spaCy + en_core_web_sm** | 3.8.x |
| Near-dedup | **MinHash LSH** | — |
| LLM observability | **LangSmith** | — |
| ML tracking | **MLflow** | 3.x |
| Database | **PostgreSQL** (Railway) | 18 |
| Cache | **Redis** (Railway) | — |
| REST API | **FastAPI + uvicorn** | 0.168 |
| Tools for Claude | **MCP Python SDK** | 2.4 |
| Scheduling | **APScheduler** | 3.x |
| Metrics | **Prometheus client** | 2.52 |
| Logging | **structlog** (JSON) | — |
| Data validation | **Pydantic v2** | — |
| Language | **Python** | 3.11 |

---

## Project Structure

```
marketforge-ai/
├── src/marketforge/
│   ├── agents/
│   │   ├── graphs/                  # LangGraph compiled StateGraphs
│   │   │   ├── states.py            # TypedDict state definitions (Annotated reducers)
│   │   │   ├── data_collection.py   # Dept 1 — Send API fan-out (8 scrapers)
│   │   │   ├── ml_engineering.py    # Dept 2 — conditional drift → retrain
│   │   │   ├── market_analysis.py   # Dept 3 — 7 parallel analyst nodes
│   │   │   ├── research.py          # Dept 4 — arXiv + emerging signal
│   │   │   ├── content_studio.py    # Dept 5 — weekly report generation
│   │   │   ├── user_insights.py     # Dept 6 — career gap analysis
│   │   │   ├── qa_testing.py        # Dept 7 — data integrity validation
│   │   │   ├── security.py          # Dept 8 — input sanitisation + PII
│   │   │   ├── ops_monitor.py       # Dept 9 — cost + health monitoring
│   │   │   └── master.py            # Top-level pipeline chaining all depts
│   │   ├── base.py                  # DeepAgent ABC (Plan→Execute→Reflect→Output)
│   │   ├── data_collection/         # Dept 1: scrapers, dedup coordinator, lead
│   │   ├── ml_engineering/          # Dept 2: PSI drift, feature eng, model reg
│   │   ├── market_analysis/         # Dept 3: skill demand, salary, sponsorship
│   │   ├── research/                # Dept 4: arXiv monitor, signal detection
│   │   ├── content_studio/          # Dept 5: report generator, self-review
│   │   ├── user_insights/           # Dept 6: SBERT match, sector fit, narrative
│   │   ├── qa_testing/              # Dept 7: integrity checks, drift alerts
│   │   ├── security/                # Dept 8: guardrails, injection detection
│   │   └── ops_monitor/             # Dept 9: cost tracking, alert dispatch
│   ├── cv/                          # CV analysis — GDPR-compliant, in-memory
│   │   ├── scanner.py               # Magic bytes, JS detection, AV signatures
│   │   ├── parser.py                # PDF (pdfplumber → pypdf) + DOCX
│   │   ├── ats_scorer.py            # 5-dimension deterministic ATS scoring
│   │   ├── gdpr.py                  # PII scrub, consent gate, anonymous token
│   │   └── gap_analyser.py          # demand × salary × recency ML ranking
│   ├── connectors/                  # Company boards, page fetcher, places, advert rules
│   ├── llm/                         # Gemini factory, daily budget and deadline
│   ├── market_mcp/                  # Market tools for Claude (SPEC-008)
│   ├── research/                    # Papers on topics that adverts name (SPEC-008)
│   ├── web/                         # API limits, access rules and error replies (SPEC-005)
│   ├── memory/
│   │   ├── postgres.py              # Async + sync engines, stores, checkpointer
│   │   └── redis_cache.py           # DashboardCache with TTL + invalidation
│   ├── ml/                          # Trained model wrappers (prescreen, salary)
│   ├── models/                      # Pydantic v2 data models
│   ├── nlp/
│   │   └── taxonomy.py              # 3-gate extraction (flashtext/spaCy/Gemini)
│   ├── monitoring/                  # Telegram alerts, checks and run reports (SPEC-006)
│   ├── config/
│   │   └── settings.py              # Pydantic BaseSettings — all env vars typed
│   └── utils/
│       ├── cost_tracker.py          # Per-run LLM token + cost tracking
│       └── logger.py                # structlog JSON setup
├── api/
│   └── main.py                      # FastAPI app (kept in sync with backend repo)
├── worker.py                        # Worker for local use; the backend repo has its own version
├── tests/
│   ├── test_graphs/
│   │   └── test_smoke.py            # 15 smoke tests — zero DB/LLM I/O
│   └── …                            # one folder per part of the package
├── evals/                           # LLM evaluation: cases, scoring and report (SPEC-007)
├── docs/                            # Specs, plans, decisions, lessons and the evaluation report
├── scripts/
│   ├── bootstrap.py                 # DB schema init + skill taxonomy seed
│   └── run_pipeline.py              # Manual one-shot pipeline runner
├── airflow/dags/                    # Reference DAGs (local dev only)
├── dashboard/app.py                 # Streamlit dashboard (local dev)
└── pyproject.toml
```

---

## Quick Start

### Prerequisites

- Python 3.11
- Docker Desktop (PostgreSQL + Redis locally)
- [Google Gemini API key](https://aistudio.google.com/) — free tier
- [Adzuna API key](https://developer.adzuna.com/) — free
- [Reed API key](https://www.reed.co.uk/developers/jobseeker) — free

### 1. Clone and install

```bash
git clone https://github.com/viraj97-sl/marketforge-ai.git
cd marketforge-ai
python -m venv .venv

# Windows
.venv\Scripts\activate
# macOS / Linux
source .venv/bin/activate

pip install -e ".[dev]"
python -m spacy download en_core_web_sm
```

### 2. Configure environment

```env
# .env — never commit. Start from .env.example.

DATABASE_URL=postgresql+asyncpg://marketforge:marketforge@localhost:5432/marketforge
DATABASE_URL_SYNC=postgresql+psycopg2://marketforge:marketforge@localhost:5432/marketforge
REDIS_URL=redis://localhost:6379/0

GEMINI_API_KEY=your_gemini_api_key

ADZUNA_APP_ID=your_adzuna_app_id
ADZUNA_APP_KEY=your_adzuna_app_key
REED_API_KEY=your_reed_api_key
TAVILY_API_KEY=your_tavily_key

# LangSmith — required for Studio graph view
LANGCHAIN_TRACING_V2=true
LANGCHAIN_API_KEY=your_langsmith_key
LANGCHAIN_PROJECT=marketforge-ai

MLFLOW_TRACKING_URI=http://localhost:5001

# Telegram alerts — optional; without both values nothing is sent
TELEGRAM_BOT_TOKEN=
TELEGRAM_CHAT_ID=
```

### 3. Start infrastructure and seed DB

```bash
docker-compose up -d postgres redis
python scripts/bootstrap.py     # creates market schema + seeds skill taxonomy
```

### 4. Run the pipeline

```bash
python scripts/run_pipeline.py
```

### 5. Start API and dashboard

```bash
uvicorn api.main:app --reload --port 8000    # docs at http://localhost:8000/docs
streamlit run dashboard/app.py               # http://localhost:8501
```

---

## Pipeline Schedule (Production)

| Job | Schedule (UTC) | What runs |
|---|---|---|
| `ingest` | Tue + Thu 07:00 | scrape → dedup → NLP → market analysis → cache invalidation |
| `analysis` | Mon 07:00 | market analysis only — weekly snapshot |
| `retrain` | Sun 02:00 | PSI drift check → retrain ML models if drift exceeds threshold |
| `external_stats` | 1st of the month 03:00 | ONS, Home Office and DfE figures |
| `research` | Sun 04:00 | recent arXiv papers on topics that adverts name |
| `cache` | every 6h | Redis cache refresh |

Manual trigger: `python worker.py --run-now ingest`

In production Railway starts the worker only for `ingest`. The other jobs, except `cache`, run after it
when they are overdue.

---

## Monitoring

Failures arrive as Telegram messages ([SPEC-006](docs/specs/SPEC-006-monitoring.md)). No email is sent.

| Part | Runs | Reports |
|---|---|---|
| `monitored_run()` | around each worker job | one summary per run, crashes at once, and new problems |
| `python -m marketforge.monitoring check` | by hand | the same checks without a job |
| `.github/workflows/watchdog.yml` | every hour, on GitHub | API or website down, or data older than the schedule allows |

Set-up:

1. In Telegram, create a bot with BotFather and send your bot any message.
2. Open `https://api.telegram.org/bot<token>/getUpdates` in a browser and copy `chat.id`.
3. Set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID` on the Railway worker, and as GitHub Actions secrets.
4. Run `python -m marketforge.monitoring test-message`, then start the Watchdog workflow by hand. Both should send a message.

A finding is repeated after 24 hours at the earliest, and you hear once when it clears. No message
on a Tuesday or Thursday means that the worker did not run. GitHub switches off the hourly check
after 60 days without activity in the repository; turn it on again under Actions.

---

## API Endpoints

| Method | Path | Description |
|---|---|---|
| `GET` | `/api/v1/health` | System status, data freshness, job count |
| `GET` | `/api/v1/market/snapshot` | Weekly snapshot: skills, salary, sponsorship rates |
| `GET` | `/api/v1/market/skills` | Skill demand index by role category |
| `GET` | `/api/v1/market/salary` | Salary p25/p50/p75 benchmarks |
| `GET` | `/api/v1/market/trending` | Rising / declining skills week-on-week |
| `GET` | `/api/v1/jobs` | Browse indexed roles with filters |
| `GET` | `/api/v1/market/cities` | Cities with the most adverts |
| `GET` | `/api/v1/market/research` | Recent papers on topics that UK adverts name |
| `GET` | `/api/v1/market/snapshot-history` | Weekly snapshot history (job count + salary) for time-series charts |
| `GET` | `/api/v1/market/external/vacancy-trend` | Real ONS vacancy trend (external, government-sourced) |
| `GET` | `/api/v1/market/external/sponsor-verification` | Home Office sponsor register cross-check |
| `GET` | `/api/v1/market/external/salary-benchmark` | ONS ASHE salary benchmark by occupation |
| `GET` | `/api/v1/market/external/graduate-outcomes` | DfE graduate employment outcomes |
| `GET` | `/api/v1/market/entry-level/skill-shift` | Entry-level vs experienced skill demand comparison |
| `GET` | `/api/v1/market/entry-level/universal-skills` | Skills common across all entry-level roles |
| `GET` | `/api/v1/market/entry-level/company-mix` | Company-type mix hiring entry-level AI/ML roles |
| `POST` | `/api/v1/career/analyse` | SBERT match + Gemini 3.8 Flash career narrative (5 req/min, 20/day) |
| `POST` | `/api/v1/career/cv-analyse` | ATS score + GDPR-compliant gap plan (3 req/hour) |
| `POST` | `/mcp` | Market tools for Claude (MCP). `MCP_ENABLED=false` switches them off |
| `GET` | `/metrics` | Prometheus metrics. 404 unless `METRICS_TOKEN` is set and sent as a bearer token |

Every error reply has the same fields:

```json
{"detail": "One or more values are missing or not valid.", "code": "invalid_request", "request_id": "…"}
```

`request_id` is also in the `X-Request-ID` header and in the logs.

### API settings

| Variable | Default | Meaning |
|---|---|---|
| `METRICS_TOKEN` | empty | Token for `/metrics` |
| `IP_HASH_KEY` | random per process | Key for the hashes that replace client addresses in the security log |
| `API_RATE_HEALTH_PER_MINUTE` | 60 | Requests per client address |
| `API_RATE_MARKET_PER_MINUTE` | 100 | Shared by all market routes |
| `API_RATE_JOBS_PER_MINUTE` | 60 | |
| `API_RATE_CAREER_PER_MINUTE`, `API_RATE_CAREER_PER_DAY` | 5, 20 | `/career/analyse` |
| `API_RATE_CV_PER_HOUR` | 3 | `/career/cv-analyse` |
| `API_RATE_METRICS_PER_MINUTE` | 10 | |
| `API_RATE_OTHER_PER_MINUTE` | 100 | Any other address |
| `API_CV_MAX_PAGES`, `API_CV_PARSE_TIMEOUT_S`, `API_CV_PARSE_MEMORY_MB` | 20, 15, 512 | Limits for reading one CV |
| `API_DB_STATEMENT_TIMEOUT_S` | 5 | Longest query on PostgreSQL |
| `API_HEALTH_CACHE_S` | 10 | How long a health result is reused |
| `API_SECURITY_LOG_DAYS` | 30 | How long security log rows are kept |

The website renders on its server, so many visitors can share one client address. How the address is chosen is described in `src/marketforge/web/client.py`. LangSmith tracing is always off in the API process; the `LANGCHAIN_*` variables apply to the pipeline only.

---

## Tests

```bash
pytest                                       # everything: 2,695 passed on 2026-12-26
pytest tests/test_graphs/test_smoke.py -v    # quick smoke tests
python -m evals --help                       # LLM evaluation
```

CI also checks lint, types on a list of modules, secrets and known vulnerabilities.

The smoke tests use no database or LLM:
- All 10 graphs compile and import cleanly
- Security graph detects prompt injection attempts
- PII scrubbing removes email, UK postcode, NI number
- Field length enforcement (max 5,000 chars)
- Checkpointer falls back to `MemorySaver` when Postgres is unavailable
- State `TypedDict` reducers validate correctly

---

## Cost Model

Hard limits: $2 of model calls per pipeline run and $1 a day for the API (`API_LLM_DAILY_BUDGET_USD`).
The figures below are estimates. Google doubles the price of Gemini 3.8 Flash on 1 January 2027.

| Item | Cost |
|---|---|
| Gemini Flash — Gate 3 NLP (~50 jobs/run × 2/week) | ~$0.02/run |
| Gemini 3.8 Flash — career analysis (on-demand) | ~$0.01/query |
| Gemini 3.5 Flash-Lite — CV gap plan (on-demand) | ~$0.003/query |
| PostgreSQL (Railway hobby) | $0/month |
| Redis (Railway hobby) | $0/month |
| **Total at 2 pipeline runs/week** | **~$0.20–0.40/month** |

---

## Local Services Reference

| Service | URL | Credentials |
|---|---|---|
| FastAPI docs | http://localhost:8000/docs | — |
| Streamlit dashboard | http://localhost:8501 | — |
| MLflow | http://localhost:5001 | — |
| Prometheus | http://localhost:9090 | — |
| PostgreSQL | localhost:5432 | marketforge / marketforge |
| Redis | localhost:6379 | — |

---

## Author

**Viraj Bulugahapitiya** · AI Engineer · MSc Data Science, University of Hertfordshire (2026)

Portfolio project demonstrating production-grade AI engineering: LangGraph multi-agent orchestration, 3-gate NLP pipelines, async FastAPI, GDPR-compliant CV processing with deterministic ATS scoring, and Railway + Vercel deployment — at sub-$5/month infrastructure cost.

[marketforge.digital](https://marketforge.digital) · [GitHub](https://github.com/Viraj97-SL)
