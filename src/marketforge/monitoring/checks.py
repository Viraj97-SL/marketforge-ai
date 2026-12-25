"""
The checks. Pure functions: data in, findings out.

A check returns None when there is nothing to judge it by. That is not the same
as "no findings", which means that an earlier finding has cleared.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from datetime import datetime, timedelta
from statistics import median

from marketforge.agents.data_collection.source_health import (
    MIN_TYPICAL_YIELD,
    SHARP_DROP_RATIO,
    ZERO_RUNS_BEFORE_PAUSE,
    sharp_drops,
)
from marketforge.monitoring.capture import LogEvent
from marketforge.monitoring.findings import CRITICAL, INFO, WARNING, Finding
from marketforge.monitoring.readings import Run, SkillCoverage, Snapshot, SourceReport
from marketforge.monitoring.schedule import SCHEDULE

Findings = list[Finding]

LONGEST_RUN = timedelta(hours=3)
# Longer than the wait from Thursday to Tuesday, so the next run always sees it.
STUCK_WINDOW = timedelta(days=6)
SOURCE_WINDOW = timedelta(days=8)  # older entries belong to sources we removed
SNAPSHOT_MAX_AGE = timedelta(days=6)  # Thursday to Tuesday, plus a day
EXTERNAL_MAX_AGE = timedelta(days=45)
MIN_JOBS_TO_JUDGE = 20
MAX_SHARE_WITHOUT_SKILLS = 0.3
MIN_JOBS_NEEDING_AI = 5
_LOGS = "Open the worker's logs in Railway"


def _day(moment: datetime) -> str:
    return f"{moment:%a %d %b %H:%M} UTC"


def check_late(last_success: Mapping[str, datetime | None], now: datetime) -> Findings:
    """Jobs with no successful run since they were due, allowing for the grace."""
    findings = []
    for job, schedule in SCHEDULE.items():
        last = last_success.get(job)
        if last is not None and last >= schedule.last_due(now - schedule.grace):
            continue
        ran = f"last succeeded on {_day(last)}" if last else "has no successful run on record"
        findings.append(
            Finding(
                f"late:{job}",
                CRITICAL if job == "ingest" else WARNING,
                f"The {job} job is late: it {ran}. Check the worker's cron and logs in Railway, "
                f"then run `python worker.py --run-now {job}`.",
            )
        )
    return findings


def check_stuck(runs: Sequence[Run], now: datetime) -> Findings:
    """Runs that never said they ended, which is what a killed process leaves."""
    return [
        Finding(
            f"stuck:{run.run_id}",
            CRITICAL if run.job == "ingest" else WARNING,
            f"The {run.job} run of {_day(run.started_at)} never finished. It was probably killed, "
            f"for example for lack of memory. {_LOGS} and search for {run.run_id}.",
            recovers=False,
            repeats=False,
        )
        for run in runs
        if run.status == "running" and LONGEST_RUN < now - run.started_at < STUCK_WINDOW
    ]


def check_failed(runs: Sequence[Run]) -> Findings:
    """Jobs whose latest finished run failed. `runs` is newest first."""
    latest: dict[str, Run] = {}
    for run in runs:
        if run.status != "running":
            latest.setdefault(run.job, run)
    return [
        Finding(
            f"failed:{job}",
            CRITICAL,
            f"The last {job} run failed on {_day(run.started_at)}"
            f" ({', '.join(run.errors) or 'no reason recorded'})."
            f" {_LOGS} and search for {run.run_id}.",
        )
        for job, run in latest.items()
        if run.status not in ("success", "complete")  # the LangGraph pipeline says "complete"
    ]


def _source_finding(name: str, report: SourceReport, zero_streak: bool) -> Finding | None:
    reason = f": {report.reason[:200]}" if report.reason else ""
    if report.status in ("failed", "blocked"):
        advice = (
            "The site refuses us, so slow down or switch it off."
            if report.status == "blocked"
            else "Check its address, its API key and whether the site changed."
        )
        text = f"Job source {name} {report.status}{reason}. {advice}"
        return Finding(f"source:{name}", WARNING, text)
    if report.status == "partial":
        text = f"Job source {name} worked only in part{reason}. Fix or remove the parts named."
        return Finding(f"source:{name}", INFO, text)
    if zero_streak and report.paused_until:
        text = (
            f"Job source {name} found no jobs in {ZERO_RUNS_BEFORE_PAUSE} runs in a row and is "
            f"paused until {_day(report.paused_until)}. Check by hand that it really has none."
        )
        return Finding(f"source:{name}", WARNING, text)
    return None


def check_sources(sources: Mapping[str, SourceReport], now: datetime) -> Findings | None:
    """Sources that failed, were refused, worked in part or were paused."""
    if not sources:
        return None
    recent = {n: r for n, r in sources.items() if now - r.last_run < SOURCE_WINDOW}
    found = (
        _source_finding(name, report, zero_streak=report.count == 0)
        for name, report in recent.items()
    )
    return [finding for finding in found if finding]


def check_drops(sources: Mapping[str, SourceReport], now: datetime) -> Findings | None:
    """Sources far below their usual number of jobs. The rule is source_health's."""
    if not sources:
        return None
    return [
        Finding(
            f"drop:{name}",
            WARNING,
            f"Job source {message}. Compare with the site: a changed page or a lost board "
            "looks like this.",
        )
        for name, report in sources.items()
        if now - report.last_run < SOURCE_WINDOW
        for message in sharp_drops({name: report.count}, {name: list(report.history)})
    ]


def latest_reports(sources: Mapping[str, SourceReport]) -> dict[str, SourceReport]:
    """Only the sources that took part in the last collection."""
    newest = max((report.last_run for report in sources.values()), default=None)
    return {name: report for name, report in sources.items() if report.last_run == newest}


def check_collection(sources: Mapping[str, SourceReport], runs: Sequence[Run]) -> Findings | None:
    """The last ingest as a whole: it saw no jobs, or left no report of its sources."""
    ingest = next((r for r in runs if r.job == "ingest" and r.status == "success"), None)
    if ingest is None:
        return None
    latest = latest_reports(sources)
    if not latest or next(iter(latest.values())).last_run < ingest.started_at:
        text = (
            f"The ingest run of {_day(ingest.started_at)} saved no report of its sources, so "
            f"their state is unknown. {_LOGS} and search for data_collection.state_persist_failed."
        )
        return [Finding("collection:unreported", WARNING, text)]
    if sum(report.count for report in latest.values()) == 0:
        text = (
            f"The ingest run of {_day(ingest.started_at)} saw no jobs at all from "
            f"{len(latest)} sources. Check the worker's network access and API keys."
        )
        return [Finding("collection:zero", CRITICAL, text)]
    return []


def check_skills(coverage: SkillCoverage) -> Findings | None:
    """Recent jobs in which no skill was found although the text is long enough."""
    if coverage.jobs < MIN_JOBS_TO_JUDGE:
        return None
    share = coverage.without_skills / coverage.jobs
    if share <= MAX_SHARE_WITHOUT_SKILLS:
        return []
    text = (
        f"No skills were found in {share:.0%} of the {coverage.jobs} recent jobs that have a full "
        "description. Skill figures on the site are too low. Check that the spaCy model is "
        "installed and that Gemini answers."
    )
    return [Finding("skills:missing", WARNING, text)]


def _snapshot_drop(snapshots: Sequence[Snapshot]) -> Finding | None:
    latest, *earlier = snapshots
    usual = median(s.job_count for s in earlier) if earlier else 0
    collapsed = usual >= MIN_TYPICAL_YIELD and latest.job_count < usual * SHARP_DROP_RATIO
    if latest.job_count and not collapsed:
        return None
    text = (
        f"The market snapshot for the week of {latest.week_start} has {latest.job_count} jobs; "
        f"it usually has about {usual:.0f}. The site shows this number. Check which sources fell."
    )
    return Finding("snapshot:collapsed", CRITICAL, text)


def check_snapshots(snapshots: Sequence[Snapshot], now: datetime) -> Findings:
    """The weekly snapshot, which most pages of the site are drawn from. Newest first."""
    if not snapshots:
        text = "There is no weekly snapshot, so the market pages are empty. Run the analysis job."
        return [Finding("snapshot:missing", CRITICAL, text)]
    findings = []
    computed = snapshots[0].computed_at
    if computed is None or now - computed > SNAPSHOT_MAX_AGE:
        when = f"was last updated on {_day(computed)}" if computed else "has no date"
        text = (
            f"The weekly snapshot {when}, so the site shows old figures. {_LOGS} and search for "
            "market_analyst, then run the analysis job."
        )
        findings.append(Finding("snapshot:stale", CRITICAL, text))
    if drop := _snapshot_drop(snapshots):
        findings.append(drop)
    return findings


def check_llm(runs: Sequence[Run], coverage: SkillCoverage, cap_usd: float) -> Findings | None:
    """AI spend of the last ingest: too much, or none although jobs needed it."""
    ingest = next((r for r in runs if r.job == "ingest" and r.status != "running"), None)
    if ingest is None or ingest.llm_calls is None:
        return None
    if ingest.llm_cost_usd >= cap_usd:
        text = (
            f"The last ingest spent ${ingest.llm_cost_usd:.2f} on AI calls and reached its limit "
            f"of ${cap_usd:.2f}. Jobs left over wait for the next run. Look for a jump in new "
            "jobs or longer prompts before you raise COST_CAP_USD."
        )
        return [Finding("llm:budget", WARNING, text)]
    if ingest.llm_calls == 0 and coverage.without_skills >= MIN_JOBS_NEEDING_AI:
        text = (
            f"The last ingest made no AI calls, although {coverage.without_skills} jobs have no "
            "skills yet. Check GEMINI_API_KEY, the model names and the spaCy model."
        )
        return [Finding("llm:no_calls", WARNING, text)]
    return []


def check_external(current: Mapping[str, datetime | None], now: datetime) -> Findings:
    """Official statistics that are missing or were not refreshed for 45 days."""
    findings = []
    for name, when in current.items():
        if when is not None and now - when <= EXTERNAL_MAX_AGE:
            continue
        state = f"were last refreshed on {_day(when)}" if when else "were never loaded"
        text = (
            f"The official statistics '{name}' {state}. Run "
            "`python worker.py --run-now external_stats` and check its warnings."
        )
        findings.append(Finding(f"external:{name}", WARNING, text))
    return findings


def check_alert_log(problem: str | None) -> Findings:
    """`problem` is why a test write failed, or None if it worked."""
    if problem is None:
        return []
    text = (
        f"Alerts cannot be saved in market.alert_log ({problem}), so messages may repeat. "
        "Check the database's free space and permissions."
    )
    return [Finding("alert_log:write", WARNING, text)]


def check_log_events(events: Sequence[LogEvent]) -> Findings:
    """Problems that code logged and then carried on from."""
    ordered = sorted(events, key=lambda e: (e.level == "warning", -e.count))
    return [
        Finding(
            f"log:{event.name}",
            INFO if event.level == "warning" else WARNING,
            f"Logged {event.count}x as {event.level}: {event.name}"
            + (f" ({event.sample})" if event.sample else ""),
            recovers=False,
        )
        for event in ordered
    ]
