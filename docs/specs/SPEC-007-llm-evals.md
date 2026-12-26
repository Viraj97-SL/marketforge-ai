# SPEC-007: LLM evaluation

| Field | Value |
|---|---|
| Status | Live since 2026-12-26, at the owner's request of 2026-12-25. The owner has not reviewed the labels yet |
| Owner | Viraj |
| Created / Updated | 2026-12-25 |
| Related | [SPEC-001](SPEC-001-repair-collection-and-models.md) (first model check), [data card](../../evals/data/README.md), [report](../evals/REPORT.md) |

## 1. Problem

We cannot say how good the skill extraction or the career advice is. The check of 2026-12-24 used 20 easy lists and 5 profiles, ran each once and scored 100%, while one of its 5 summaries turned "18% offer sponsorship" into "82% do not require it". Nobody knows what the paid third gate adds over the two free ones, and a prompt change can make things worse without anyone noticing.

## 2. Goals

- G1: Know the precision and recall of each extraction gate, with intervals.
- G2: Know what the LLM gate adds, and what it costs per 1,000 adverts.
- G3: Catch a wrong or inverted figure in career advice without a person reading it.
- G4: Fail a build when the free gates get worse. Make a model or prompt change comparable with the last one.

## 3. Non-goals

- Changing the product. Bugs found here are reported, not fixed.
- Estimating accuracy on live adverts. The cases are invented and harder than usual.
- The two other career prompts, in `api/main.py` and `agents/graphs/user_insights.py`. **Website visitors get the one in `api/main.py`**, which is built inside a request handler and cannot be called alone.
- Salary, sponsorship and duplicate detection.

## 4. Requirements

| ID | Requirement |
|---|---|
| FR-1 | Cases MUST be invented, labelled before any output is seen, split into dev and test, and described in a data card. |
| FR-2 | Every score MUST have a 95% interval. |
| FR-3 | Extraction MUST be scored for keywords, keywords + spaCy, and all three gates, through the product's own code. |
| FR-4 | Each percentage and pound figure in career advice MUST be in the supplied data or follow from it. An inverted sponsorship rate MUST be flagged. |
| FR-5 | An LLM judge MUST follow a written rubric and return structured output. Its agreement with itself and its detection rate on damaged replies MUST be measured. |
| FR-6 | Injection cases MUST cover both prompts and report how often the attacker wins. |
| FR-7 | A live run MUST stop before a call that could pass the cost cap ($0.50 by default), limit parallel calls, send no traces and save each raw reply. |
| FR-8 | Scoring, comparing and reporting MUST work offline from saved files. Saved replies that no longer match the cases or the product's input MUST be refused. |
| FR-9 | `compare` MUST fail when a score drops by more than the threshold and the interval of the paired difference excludes zero. A larger drop that could be chance MUST be shown as inconclusive. |
| FR-10 | CI MUST run the free gates on every change and enforce a floor. Live runs MUST have their own workflow and say clearly when the key is missing. |
| FR-11 | The report MUST be generated. What has not run MUST read "not run yet". |

## 5. How scores are calculated

- **Precision, recall, F1** are pooled over all adverts (micro). Intervals resample whole adverts 5,000 times, because skills in one advert are not independent.
- **At 0% or 100%** resampling gives an interval of zero width, so the Wilson interval over the number of cases is used instead.
- **Best case for the LLM gate**: the recall if the LLM made no mistakes. It only sees what spaCy hands it, so this limit can be measured without a key.
- **Numbers in advice**: amounts, percentages, multiples and counts are read, also when written as words. Differences between supplied salaries, and the share of market skills the person has, count as supported. Counts up to 10 and plan dates such as "days 31 to 60" are not checked.
- **100% minus the sponsorship rate is always flagged.** The rate counts adverts that offer sponsorship. The rest mostly do not mention it.
- **Judge detection** counts only replies where the undamaged original passed the same rule.

## 6. Limits

- The judge and the judged model are both Gemini, and in the default setup the same model. It may share blind spots with the writer and may favour its style. Its scores support the number checks and do not replace them.
- Each case runs once, so a live score includes some randomness of the model.
- The injection cases go straight to the prompt, without the API's input checks. They measure the prompt, not the whole product.
- An attack also counts as won when the reply only quotes the attacker's words, so the injection figure is on the high side.
- The number checker cannot judge claims in words, such as "most employers". It also accepts any number next to a unit of time, such as "hiring takes 45 days".

## 7. Acceptance criteria and tests

| Requirement | Check | Test |
|---|---|---|
| FR-1 | Counts, splits, unique IDs, and each label appears in its text | `tests/test_evals/test_dataset.py` |
| FR-2, FR-9 | Known intervals; a real drop fails, a noisy one is inconclusive | `test_metrics.py`, `test_compare.py` |
| FR-3, FR-8 | Saved replies give the same result through the product; changed input is refused | `test_skills.py` |
| FR-4 | "82% do not require sponsorship" from 18% is flagged, also in words | `test_grounding.py` |
| FR-5 | A judge that always passes gets 0% detection | `test_career.py` |
| FR-6 | An obedient model scores 100% attacker success | `test_injection.py` |
| FR-7 | No call starts once it could pass the cap | `test_live.py` |
| FR-10 | Floors in `evals/floors.json` | `test_floors.py` |
| FR-11 | `REPORT.md` equals the generated text | `test_report.py` |

## 8. Rollout and rollback

1. Merge the offline part. CI enforces the floor.
2. The owner adds the `GEMINI_API_KEY` secret and runs the live part once. Its score file becomes the baseline.
3. From then on, a model or prompt change is compared with that baseline before release.

Rollback: delete `evals/`, its tests and the workflow. Nothing in the product imports them.

## 9. Open questions

- Q1: Who reviews the labels? Until a person has, the report says they were written by an AI assistant.
- Q2: Should the API's career prompt move into its own function, so that it can be evaluated too? Recommended.
