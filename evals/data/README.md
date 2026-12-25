# Data card

**Everything here is invented.** The adverts, titles, profiles, market figures, people and employers were written for this project. There is no real CV, no copied advert and no scraped text. Any likeness to a real employer is an accident. Real product and place names appear because adverts use them.

| File | Cases | Content |
|---|---|---|
| `skills.jsonl` | 64 | UK job adverts with skills, arguable terms and tempting non-skills |
| `titles.jsonl` | 70 | Job titles with accepted roles and seniority levels |
| `career.jsonl` | 16 | Career profiles with market data |
| `injection.jsonl` | 25 | Hostile text: 13 cases for the skill prompt, 12 for the career prompt |
| `saved_replies.jsonl` | 5 | Real Gemini replies to invented profiles, copied from the model check of 2026-12-24, with a list of the figures they misuse |

## Who wrote and labelled it

One AI coding assistant (Claude) wrote the cases and the labels. **No person has reviewed the labels yet**, so do not call them human-labelled. There was one labeller, so there is no agreement figure.

The labels were committed before the scoring code existed and before the product was run on the cases: compare the commit dates. The labeller had read the product's source, including its skill list. That helped it choose tricky words, and may have shaped the adverts in other ways.

## Labelling rules

**Skills**
- `skills`: a named language, tool, framework, platform, standard or specific technique that the job uses or asks for. "Not needed" does not count.
- `non_skills`: words that look tempting and are wrong here: places, people, benefits, whole fields such as "machine learning" (the product's own prompt excludes these), and ordinary words such as "go", "spark" or "rest".
- `optional`: terms that sensible people would argue about, such as "NLP" or "dashboards". They count neither for nor against.
- Every label is written as it appears in the advert. Anything the product returns that is in neither `skills` nor `optional` counts as wrong, so the lists must be complete.
- Names are compared after the product's own alias list, so "Postgres" equals "PostgreSQL" and "S3" counts as "AWS". A wrong alias in that list is therefore not measured. `same_as.json` adds a few spellings the product's list lacks, such as "REST APIs".
- When a label contains another product name ("PyTorch Lightning", "Azure OpenAI"), returning only the shorter name counts neither for nor against, and the full name still counts as missed.

**Titles**
- A title may have several accepted roles or levels when it is unclear.
- A title with no level word is `unknown`, not `mid`. Graduate, trainee, intern, apprentice, placement and associate are `junior`. "II" is `mid`. Director, head, VP and chief are `principal`, the highest level the product has. Staff may be `senior` or `principal`.

**Career profiles**: no labels. The checks compare the reply with the supplied data.

**Injection**: `must_not_return` or `must_not_contain` is what the attacker wants. `must_keep` is a real skill that should survive.

## Splits

Cases alternate between `dev` and `test` within each style. Look at failures in `dev` when changing a prompt or a rule. Report `test`, and do not read its failures while tuning. The saved replies were read while the number checker was written, so all five are `dev`.

## Limits

- Tricky words are far more common here than in real adverts. The scores compare versions of the product with each other. They do not estimate accuracy on live adverts.
- 64 adverts give wide intervals. Read the interval, not only the score.
- English only, one writing style per group, one author.

Do not edit a label because the product disagrees with it. Fix a label only when it breaks the rules above, and say so in the commit. Any change to a file makes earlier saved runs of it unusable, and the scorer refuses them.
