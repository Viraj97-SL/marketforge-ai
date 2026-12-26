# SPEC-006: Monitoring and Telegram alerts

| Field | Value |
|---|---|
| Status | Live since 2026-12-26, at the owner's request of 2026-12-25 |
| Owner | Viraj |
| Created / Updated | 2026-12-25 |
| Related | [SPEC-001](SPEC-001-repair-collection-and-models.md) (source outcomes), [PLAN-002](../plans/PLAN-002.md) (release checks) |

## 1. Problem

Failures happen without anyone being told.

- Railway starts the worker on Tuesday and Thursday at 07:00 UTC with `--run-now ingest`, and it then exits. The Monday analysis, Sunday retrain and monthly external statistics exist only in the worker's scheduler mode, so they have never run in production.
- About 158 places in the code swallow exceptions. Many only log a warning, which nobody reads.
- A run that crashes stays `running` in `pipeline_runs` for ever.
- Source alerts are written to `market.alert_log`, which nobody looks at.

## 2. Goals and success metrics

- G1: A crashed, late or missing run reaches the owner's phone. Baseline: never.
- G2: Every finished run sends one message, so silence means something is wrong.
- G3: The owner hears about an outage of Railway itself within about an hour.
- G4: The same problem is not repeated within 24 hours.

## 3. Non-goals

- Email, in any form.
- Changing the 158 places that swallow exceptions.
- Metrics dashboards, tracing or a paid monitoring service.
- Editing `worker.py` and `api/main.py`. They are copied by hand; the pull request gives the exact changes.

## 4. Users and stories

- As the owner, I want a Telegram message that says what broke and what to do, so that I need not read logs.
- As the owner, I want to hear that things recovered, so that I can stop worrying.

## 5. Functional requirements

| ID | Requirement | Priority |
|---|---|---|
| FR-1 | Messages MUST go through the Telegram Bot API as plain text of at most 4,096 characters. Without both settings nothing is sent, and one log line says so. | P0 |
| FR-2 | The bot token MUST NOT appear in a log, an exception or a message. | P0 |
| FR-3 | During a run, every `warning`, `error` and `critical` log event MUST be counted by name with one redacted sample. | P0 |
| FR-4 | The checks MUST cover: late or missing, stuck and failed runs; source outcomes and sharp drops; zero jobs; jobs without skills; the weekly snapshot; AI spend and missing AI calls; external statistics; and writes to `alert_log`. | P0 |
| FR-5 | Each finding MUST have a key, a severity and a message that says what broke and what to do. | P0 |
| FR-6 | `monitored_run()` MUST record start and finish, store an exception by type only, send a crash at once and re-raise it. | P0 |
| FR-7 | A successful run MUST send one summary line, with new findings below it. | P0 |
| FR-8 | A finding MUST NOT be sent again within 24 hours. When it clears, one "recovered" line is sent. | P0 |
| FR-9 | A check that could not run MUST be reported, and MUST NOT count as "recovered". | P0 |
| FR-10 | An hourly check outside Railway MUST test the public API, the website and the age of the data. It alerts on the first failure and then daily. | P0 |
| FR-11 | `run_due_jobs()` MUST say which of analysis, retrain and external statistics are due, so that the Tuesday and Thursday worker can run them. | P0 |
| FR-12 | A failure in monitoring MUST NOT stop or change a job. | P0 |

## 6. Acceptance criteria

- AC-1 (FR-1): Given a 10,000-character message or a job title with Markdown and HTML, then the message is sent as plain text within the limit.
- AC-2 (FR-1): Given a 429 with `retry_after`, then one retry waits that long. Given a second failure, then nothing is raised.
- AC-3 (FR-2): Given an exception whose text holds the request address, then neither the log nor the message holds the token.
- AC-4 (FR-3): Given a swallowed exception that logs a warning in a thread, then the digest names it.
- AC-5 (FR-4): Given each fault in FR-4, on SQLite and PostgreSQL, then its finding is reported. Given healthy data, then there are none.
- AC-6 (FR-6): Given a job that raises, then the row is `failed` with the type only, a message is sent, and the same exception reaches the caller.
- AC-7 (FR-8): Given the same finding twice in a day, then it is sent once. When it clears, "recovered" is sent once.
- AC-8 (FR-9, FR-12): Given a database that is down, then the job still runs, and the message says the database cannot be read.
- AC-9 (FR-10): Given a last ingestion on Thursday, then Monday gives no alert, and Tuesday after 10:00 UTC does.
- AC-10 (FR-11): Given a retrain that never ran, then it is due.

## 7. Non-functional requirements

| ID | Category | Requirement |
|---|---|---|
| NFR-1 | Security | Log samples and scraped text are redacted and shortened. Workflow permissions are read-only. |
| NFR-2 | Quality | 90% test coverage on new code, `mypy --strict`, and no network calls in tests. |
| NFR-3 | Dependencies | No new package. The outside check uses only the standard library. |

## 8. Interfaces and data

- Settings: `TELEGRAM_BOT_TOKEN` and `TELEGRAM_CHAT_ID`, as Railway variables on the worker and as GitHub Actions secrets.
- Commands: `python -m marketforge.monitoring check` and `python -m marketforge.monitoring test-message`.
- No table changes. Sent findings are rows in `market.alert_log` with department `monitoring`. `alert_id` starts with the finding's key, and `acknowledged_at` is set when it clears.
- `pipeline_runs.completed_at` is no longer set while a run is still `running`. It was set halfway through ingestion, so `/health` reported a killed run as fresh data.

| Job | Due (UTC) | Reported late after |
|---|---|---|
| `ingest` | Tuesday and Thursday 07:00 | 3 hours |
| `analysis` | Monday 07:00 | 4 days |
| `retrain` | Sunday 02:00 | 5 days |
| `external_stats` | 1st of the month 03:00 | 7 days |

The last three wait for the next Tuesday or Thursday worker, so their limits are longer.

## 9. Edge cases and failure modes

- `except: pass` with no log line cannot be captured. The checks on results are the only cover for it.
- A process that is killed sends nothing. The outside check notices the old data, and the next run reports the stuck row.
- GitHub can delay scheduled workflows. It also switches them off in a public repository after 60 days without activity.
- GitHub emails the owner about failed workflows. The outside check therefore passes once Telegram has accepted the alert, and fails only when it could not deliver it.
- If a message times out after Telegram accepted it, the retry sends it twice.
- ASHE salary data changes yearly and its agent then skips the download, so its last good check counts, not the age of the data.

## 10. Assumptions

These limits are first guesses, not measured against production:

- A1: More than 30% of recent jobs with a full description but no extracted skill is a fault.
- A2: A snapshot with under half the usual job count is a fault.
- A3: No run takes longer than 3 hours.

## 11. Open questions

- Q1: The daily budget for AI calls made by the API lives in Redis and is not checked here. Should it be?

## 12. Rollout and rollback

1. Create the bot, then add both values in Railway and in GitHub.
2. Run `test-message` and start the watchdog workflow by hand.
3. Release the package, then the worker changes from the pull request.

Expect several findings in the first message, because some jobs have never run. Rollback: remove the settings, and nothing is sent.

## 13. Traceability

| Requirement | Acceptance criteria | Planned tests | Status |
|---|---|---|---|
| FR-1, FR-2 | AC-1 to AC-3 | `tests/test_monitoring/test_telegram.py` | Built, live check pending |
| FR-3 | AC-4 | `tests/test_monitoring/test_capture.py` | Built, live check pending |
| FR-4, FR-5, FR-9 | AC-5, AC-8 | `tests/test_monitoring/test_checks.py`, `tests/test_monitoring/test_assess.py` | Built, live check pending |
| FR-6, FR-7, FR-12 | AC-6, AC-8 | `tests/test_monitoring/test_report.py` | Built, live check pending |
| FR-8 | AC-7 | `tests/test_monitoring/test_delivery.py` | Built, live check pending |
| FR-10 | AC-9 | `tests/test_ci/test_watchdog.py` | Built, live check pending |
| FR-11 | AC-10 | `tests/test_monitoring/test_schedule.py` | Built, needs the worker change |
