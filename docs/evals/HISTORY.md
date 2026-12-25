# Score history

Written by hand after a change to the rules, the prompts or the models. Current scores: [REPORT.md](REPORT.md).

## 2026-12-25: skill and title rules

The rules were tuned on the 32 `dev` adverts and 37 `dev` titles, then scored on the held-out `test` half, once after tuning and once after a code review. Quote the `test` columns: `dev` shows how well the rules fit cases that were used to write them.

| Free rules, no model | `test` before | `test` after | `dev` before | `dev` after |
| --- | --- | --- | --- | --- |
| Skill precision | 84.0% | 94.3% | 85.3% | 98.6% |
| Skill recall | 44.7% | 58.9% | 62.4% | 96.0% |
| Skill F1 | 58.3% | 72.5% | 72.1% | 97.3% |
| Tempting non-skills taken | 8.4% | 3.8% | 11.9% | 0.7% |
| Title role | 84.8% | 84.8% | 83.8% | 100.0% |
| Title seniority | 87.9% | 97.0% | 81.1% | 100.0% |

With the model added (`gemini-3.5-flash-lite`), F1 on `test` went from 68.1% to 76.7%, recall from 57.4% to 65.2%, and tempting non-skills taken from 9.2% to 3.8%. Both are single live runs. The model was asked about 39 adverts instead of 46.

`test` was not fully blind: a list of typical mistakes, seen before the change, came from both halves. The next round should add new held-out cases.
