# Evaluation

Current scores: [REPORT.md](REPORT.md). How to run it: [evals/README.md](../../evals/README.md).

# Earlier model checks

Run `python docs/evals/gemini_model_check.py --out docs/evals/<date>-gemini-models.json` before changing a model.
Add `--models fast,deep` once per pair to compare. All cases are invented.

## 2026-12-24 (SPEC-001, T4)

| Pair | Skill terms found | Wrong terms kept | Career summaries | Cost |
|---|---|---|---|---|
| `gemini-3.5-flash-lite`, `gemini-3.8-flash` | 55 of 55 | 0 | 5 of 5 usable, no pound figures that were not in the data | $0.041 |
| `gemini-2.5-flash`, `gemini-2.5-pro` | none | none | none | $0 |

The 2.5 models answer "model not found", so there is no old result to compare with.

What to know when reading this:
- Each case ran once, and the skill lists are clearer than real adverts. A perfect score here does not mean perfect on live data.
- Summaries took 19 to 25 seconds each with 25 calls running at once.
- One summary misread its data. It turned "18% offer sponsorship" into "82% of opportunities do not require visa sponsorship". The prompt should define that figure; this is not fixed yet.
