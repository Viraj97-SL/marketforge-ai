# Evaluation

Measures the skill gates, the job-title rules, the career prompt and prompt injection.
Why and how: [SPEC-007](../docs/specs/SPEC-007-llm-evals.md). Cases: [data card](data/README.md).
Scores: [report](../docs/evals/REPORT.md).

Run everything from the repository root, with `pip install -e ".[dev]"` and
`python -m spacy download en_core_web_sm` done first.

## Free, no key

```bash
python -m evals offline      # writes evals/results/offline.json
python -m evals report       # writes docs/evals/REPORT.md
```

## Live, needs GEMINI_API_KEY

```bash
python -m evals run --suite all --dry-run --out run.json    # counts the calls, sends nothing
python -m evals run --suite all --out evals/results/live-run.json
python -m evals score evals/results/live-run.json           # writes evals/results/live.json
python -m evals report
```

`run` stops before a call that could pass `--max-usd` (default 0.50) and exits with 1 if any reply is missing. An incomplete run can be scored, but not compared.

**Cost.** The full run is 123 calls. An estimate from the calls of 2026-12-24 and 25 is about $0.33 until 31 December 2026. The price of `gemini-3.8-flash` doubles on 1 January 2027, so expect about $0.65 and pass `--max-usd 1.00`. `--split test --no-judge` is 44 calls, about $0.22 at the new price.

The same run is in GitHub under Actions, "LLM evaluation". It needs the `GEMINI_API_KEY` secret. Every Monday it runs the held-out half without the judge.

## Before you change a prompt, a model or a gate

```bash
python -m evals compare evals/results/live.json new-scores.json
```

It exits with 1 when a score drops by more than 2 points (`--threshold 0.02`) and the interval of the paired difference excludes zero. It exits with 2 when the files cannot be compared. "Inconclusive" means the drop is large enough to matter but could be chance: look at the cases, or add more.

Tune on `dev` only (`--split dev`), then check once on `test`.

## Market tools (MCP)

```bash
python -m evals tools        # 20 questions, about $0.08; writes evals/results/tool-use.json
```

The model gets the real server and its tool descriptions. The figures behind the tools are invented, so a remembered figure cannot pass as a quoted one. Four checks: the right tool, the right filters, no number that is missing from the tool replies, and the sample size is given.

Result of 26 December 2026 with `gemini-3.8-flash`: 20 of 20 answered with the right tool and filters, no invented number, and the sample size in 16 of 16 where a tool gave one.

Limits:
- It was tested with Gemini, the model we have a key for. Claude may choose differently.
- One AI assistant wrote the questions, and no person has reviewed them. Twenty questions show large faults only: with 20 of 20, the true rate could still be about 84%.
- A first run answered 19 of 20. After it, the turn limit rose from 4 to 6, and the scorer learned that "25th percentile" and numbered headings are not invented figures. The prompt and the tools did not change.
- Only numbers are checked. A wrong statement without a number is not found.
