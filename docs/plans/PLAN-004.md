# PLAN-004: AI-assisted scraper

| Field | Value |
|---|---|
| Status | Approved. T1 to T5 built, T6 run on 2026-12-26, T7 not started |
| Spec | [SPEC-003](../specs/SPEC-003-job-finding-arm.md), FR-10 to FR-16 (approved 2026-12-25) |
| Follows | [PLAN-003](PLAN-003.md), T10 |

## Approach

For a company without a job board we can read, a model looks at the careers page **once** and writes a recipe: which elements hold a job, its title, its place and its link. Ordinary code runs the recipe on every later visit. The model is asked again only when the recipe stops working.

```
page ─ PageFetcher + robots.txt ─ clean ─┬─ recipe works ───────────────► jobs
                                         ├─ no vacancies ───────────────► empty
                                         ├─ jobs loaded by JavaScript ──► needs_browser
                                         └─ no recipe, or it broke
                                              └─ one model call a week ─ check ─┬─ store recipe ► jobs
                                                                                └─ failed, quarantine
```

## Decisions

- **Recipes are data.** Six CSS selectors in a strict schema. Only a small part of CSS is allowed, with no functions that search text. Nothing in a recipe is ever executed.
- **The model has no tools, and its reply is not trusted.** With the recipe it names up to 5 jobs it can see. One that is not on the page goes to quarantine and the recipe is rejected. The recipe must find all of them, and at least 3 jobs in total.
- **Jobs come from the page, never from the model.** Each value is read from the page by the recipe. Hidden elements, scripts and comments are removed first. No place means no job. A date or pay that is not clearly stated stays empty.
- **Limits.** $0.50 per run for scraping, counted in the run's $2.00 as well. A call is made only if its worst case still fits both. A call that times out is counted at its worst case.
- **No browser.** Pages that need JavaScript are counted and reported. If there are many, a browser is a separate proposal.

## Tasks

- [x] **T1. Recipes** (FR-10, FR-11, FR-14). Schema, cleaning, extraction and checks. Tests: AC-9, AC-10.
- [x] **T2. Learning and repair** (FR-12, FR-13, FR-15). One call per site and week, with the cost limit. Tests: AC-11, AC-12.
- [x] **T3. Kinds of page** (FR-16). Tests: AC-13.
- [x] **T4. Storage.** `market.scrape_recipes` and `market.quarantined_jobs`, on SQLite and PostgreSQL. The finder adds companies without a board.
- [x] **T5. A new source, `ai_scraper`**, off by default.
- [x] **T6. Live check.** Run on real sites into a throwaway database. G4 (98% of fields right) is still open: see the results below.
- [ ] **T7. Two weeks in report-only mode**, then switch on.

## Results of the live check (T6, 2026-12-26)

The board finder looked at 124 UK employers without a known board, and the scraper then visited the careers pages of those that still had none. No model is needed for the finder.

| Step | Result |
|---|---|
| Finder | 44 boards accepted, 7 waiting for the owner, who accepted 6 of them (not Ori). The code list now has 117 |
| Scraper | 28 different companies' pages in two runs, $0.19 in total with `gemini-3.8-flash` |
| Recipes learned | 3: Cambridge Consultants, Rowden and Emotech, with 102 adverts. No invented job |
| No recipe | The other pages listed no vacancies that we could see, named only staff, or need a browser |

- **What the check found and fixed.** "Location: United Kingdom" was stored with its label. Cambridge Consultants turned out to have a Greenhouse feed, known only by `gh_jid` in its links. The finder picked a page about staff instead of the vacancies for Turing, Peak and Digital Catapult. A page without jobs was reported as a faulty model reply. Adverts such as "Speculative Talent Pipeline" are now left out.
- **G4 is not proven.** The 102 titles and places were compared with their pages by the AI assistant, not by a person, and they come from 3 sites instead of 5 to 10.
- **What it means.** Finding boards gives far more than scraping: the 44 new boards hold 90 UK AI jobs, and the scraped pages without a board hold 5.
- **Known limits.** Rowden's adverts have no address of their own, so they link to the list. Emotech's page shows no dates, so we cannot tell how old its adverts are. When a company was bought, its website can lead to the new owner's page; the scraper refuses it unless the company's name is there.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `AI_SCRAPER_ENABLED` | `false` | The off switch |
| `AI_SCRAPER_REPORT_ONLY` | `true` | Learn, extract and log, but store no jobs |
| `AI_SCRAPER_RUN_CAP_USD` | `0.50` | Most to spend per run |

## Risks

- **Selector quality is not measured.** `gemini-3.8-flash` is used because recipes are rare and reused. T6 decides whether the cheaper model is enough.
- **A page can lie about its own jobs.** The checks prove that a job is on the page, not that it is real.
- **Only the first page of a list is read**, and the description is the text next to the job, not the full advert.
- **Report-only runs count as empty.** After three, the source is paused for 6 days at a time, so it then runs about once a week.

## Rollback

Set `AI_SCRAPER_ENABLED=false`. The two tables can stay.
