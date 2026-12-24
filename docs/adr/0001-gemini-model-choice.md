# ADR-0001: Gemini models for fast and deep work

- Status: Accepted (2026-12-24, with PLAN-001)
- Date: 2026-12-24
- Deciders: Viraj
- Related: SPEC-001 (FR-13)

## Context

Gemini 2.5 Flash and 2.5 Pro had a shutdown date of 2026-12-01, and Google documents that calls to them are rerouted. In our check on 2026-12-24 they were not: both answered "model not found". We need two models: a cheap one for skill extraction on every job, and a stronger one for summaries. The budget cap is $2.00 per run. Prices are USD per million tokens, input / output.

## Options considered

### Option A: `gemini-3.5-flash-lite` (fast) and `gemini-3.8-flash` (deep)
- Pros: both stable. They are Google's named replacements.
- Cons: 3.8 Flash doubles in price on 2027-01-01.
- Cost: $0.30 / $2.50, and $0.75 / $3.75 rising to $1.50 / $7.50.

### Option B: `gemini-3.8-flash` for everything
- Pros: one model to test.
- Cons: from January, five times the input price of Flash-Lite for simple extraction.

### Option C: `gemini-3.1-pro-preview` or `gemini-4-carbon` for deep work
- Pros: aimed at harder reasoning.
- Cons: the first is a preview and the second's stability is not stated. Listed at $2 / $12 and $4 / $20. Our summaries are short and built from supplied figures.

## Decision

We choose Option A: stable models, the lowest cost, and the path Google documents.

## Consequences

- Positive: we choose the model on purpose, and recorded costs are correct.
- Negative: `temperature` is no longer available to steady the output, so the evaluation set matters more.
- Revisit if the evaluation shows weaker results, or a stable Gemini 4 model appears at a similar price.
- Sources: [deprecations](https://aistudio.google.com/docs/deprecations), [pricing](https://aistudio.google.com/docs/pricing), [migration](https://aistudio.google.com/docs/whats-new-gemini-3.8)
