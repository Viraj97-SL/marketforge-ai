"""SPEC-006 FR-4 and FR-5: what each check reports, and what it leaves alone."""

from __future__ import annotations

from datetime import date, datetime, timedelta

import pytest

from marketforge.monitoring import checks
from marketforge.monitoring.capture import LogEvent
from marketforge.monitoring.findings import CRITICAL, INFO, WARNING, Finding
from marketforge.monitoring.readings import Run, SkillCoverage, Snapshot, SourceReport
from marketforge.monitoring.schedule import SCHEDULE
from tests.test_monitoring.conftest import NOW

HOUR = timedelta(hours=1)
DAY = timedelta(days=1)
COVERED = SkillCoverage(100, 0)


def keys(findings: list[Finding] | None) -> list[str]:
    assert findings is not None
    return [f.key for f in findings]


def run(
    status: str = "success", ago: timedelta = HOUR, job: str = "ingest", **values: object
) -> Run:
    return Run(run_id=f"{job}-{ago}", job=job, status=status, started_at=NOW - ago, **values)  # type: ignore[arg-type]


def source(status: str = "ok", count: int = 50, **values: object) -> SourceReport:
    fields = {"reason": "", "last_run": NOW, "paused_until": None, "history": ()} | values
    return SourceReport(status=status, count=count, **fields)  # type: ignore[arg-type]


def snapshot(count: int = 100, weeks: int = 0, computed: datetime | None = NOW) -> Snapshot:
    return Snapshot(date(2026, 12, 21) - timedelta(weeks=weeks), count, computed)


class TestLate:
    def test_all_on_time(self) -> None:
        assert checks.check_late(dict.fromkeys(SCHEDULE, NOW), NOW) == []

    def test_never_ran(self) -> None:
        found = checks.check_late({"ingest": NOW}, NOW)
        assert keys(found) == [
            "late:analysis",
            "late:retrain",
            "late:external_stats",
            "late:research",
        ]
        assert "no successful run on record" in found[0].message
        assert "--run-now analysis" in found[0].message

    @pytest.mark.parametrize(("hour", "late"), [(9, []), (11, ["late:ingest"])])
    def test_ingest_has_three_hours(self, hour: int, late: list[str]) -> None:
        last = dict.fromkeys(SCHEDULE, NOW) | {"ingest": NOW - 2 * DAY}
        assert keys(checks.check_late(last, NOW.replace(hour=hour))) == late


class TestRuns:
    @pytest.mark.parametrize(
        ("status", "ago", "stuck"),
        [
            ("running", 2 * HOUR, 0),
            ("running", 4 * HOUR, 1),
            ("running", 5 * DAY, 1),
            ("running", 7 * DAY, 0),  # reported before
            ("success", 4 * HOUR, 0),
        ],
    )
    def test_stuck(self, status: str, ago: timedelta, stuck: int) -> None:
        found = checks.check_stuck([run(status, ago)], NOW)
        assert len(found) == stuck
        assert all(not f.recovers and not f.repeats for f in found)

    def test_only_the_latest_finished_run_counts_as_failed(self) -> None:
        recovered = [run("success"), run("failed", DAY)]
        still = [run("running"), run("failed", DAY, errors=("ValueError",))]
        assert checks.check_failed(recovered) == []
        [found] = checks.check_failed(still)
        assert found.key == "failed:ingest"
        assert "ValueError" in found.message

    def test_a_complete_langgraph_run_is_not_a_failure(self) -> None:
        assert checks.check_failed([run("complete", job="dag_master_pipeline")]) == []


class TestSources:
    @pytest.mark.parametrize(
        ("report", "severity"),
        [
            (source("failed", 0, reason="reed ConnectError"), WARNING),
            (source("blocked", 0, reason="x HTTP 403"), WARNING),
            (source("partial", 9, reason="Acme HTTP 404"), INFO),
            (source("empty", 0, paused_until=NOW + DAY), WARNING),
        ],
    )
    def test_problems(self, report: SourceReport, severity: int) -> None:
        [found] = checks.check_sources({"reed": report}, NOW) or []
        assert (found.key, found.severity) == ("source:reed", severity)
        assert report.reason in found.message

    @pytest.mark.parametrize(
        "report", [source(), source("empty", 0), source("failed", 0, last_run=NOW - 9 * DAY)]
    )
    def test_nothing_to_say(self, report: SourceReport) -> None:
        assert checks.check_sources({"reed": report}, NOW) == []

    def test_no_reports_cannot_be_judged(self) -> None:
        assert checks.check_sources({}, NOW) is None
        assert checks.check_drops({}, NOW) is None

    def test_sharp_drop(self) -> None:
        reports = {
            "reed": source(count=5, history=(50, 48, 52)),
            "new": source(count=5, history=(50,)),
            "same": source(count=45, history=(50, 48, 52)),
        }
        [found] = checks.check_drops(reports, NOW) or []
        assert found.key == "drop:reed"
        assert "returned 5 jobs; it usually returns about 50" in found.message


class TestCollection:
    def test_zero_jobs(self) -> None:
        reports = {"a": source("empty", 0), "b": source("failed", 0)}
        assert keys(checks.check_collection(reports, [run()])) == ["collection:zero"]

    def test_an_old_source_does_not_hide_zero_jobs(self) -> None:
        reports = {"a": source("empty", 0), "paused": source(count=70, last_run=NOW - DAY)}
        assert keys(checks.check_collection(reports, [run()])) == ["collection:zero"]

    @pytest.mark.parametrize("reports", [{}, {"a": source(last_run=NOW - 2 * DAY)}])
    def test_run_without_a_source_report(self, reports: dict[str, SourceReport]) -> None:
        assert keys(checks.check_collection(reports, [run()])) == ["collection:unreported"]

    def test_healthy_or_unknown(self) -> None:
        assert checks.check_collection({"a": source()}, [run()]) == []
        assert checks.check_collection({"a": source()}, []) is None


@pytest.mark.parametrize(
    ("coverage", "expected"),
    [
        (SkillCoverage(100, 31), ["skills:missing"]),
        (SkillCoverage(100, 30), []),
        (SkillCoverage(19, 19), None),
    ],
)
def test_skills(coverage: SkillCoverage, expected: list[str] | None) -> None:
    found = checks.check_skills(coverage)
    assert (found and keys(found)) == expected if expected else found == expected


@pytest.mark.parametrize(
    ("snapshots", "expected"),
    [
        ([], ["snapshot:missing"]),
        ([snapshot()], []),
        ([snapshot(0)], ["snapshot:collapsed"]),
        ([snapshot(computed=NOW - 7 * DAY)], ["snapshot:stale"]),
        ([snapshot(computed=None)], ["snapshot:stale"]),
        ([snapshot(40), snapshot(100, 1), snapshot(110, 2)], ["snapshot:collapsed"]),
        ([snapshot(60), snapshot(100, 1), snapshot(110, 2)], []),
    ],
)
def test_snapshots(snapshots: list[Snapshot], expected: list[str]) -> None:
    assert keys(checks.check_snapshots(snapshots, NOW)) == expected


class TestLLM:
    @pytest.mark.parametrize(
        ("cost", "calls", "missing", "expected"),
        [
            (2.0, 900, 0, ["llm:budget"]),
            (0.0, 0, 5, ["llm:no_calls"]),
            (0.0, 0, 4, []),
            (0.5, 10, 50, []),
        ],
    )
    def test_spend(self, cost: float, calls: int, missing: int, expected: list[str]) -> None:
        last = run(llm_cost_usd=cost, llm_calls=calls)
        found = checks.check_llm([last], SkillCoverage(100, missing), 2.0)
        assert keys(found) == expected

    @pytest.mark.parametrize("runs", [[], [run()], [run("running", llm_calls=0)]])
    def test_unknown_is_not_zero(self, runs: list[Run]) -> None:
        assert checks.check_llm(runs, SkillCoverage(100, 50), 2.0) is None


def test_external_statistics() -> None:
    current = {"fresh": NOW - 45 * DAY, "old": NOW - 46 * DAY, "never": None}
    found = checks.check_external(current, NOW)
    assert keys(found) == ["external:old", "external:never"]
    assert "never loaded" in found[1].message


def test_alert_log() -> None:
    assert checks.check_alert_log(None) == []
    [found] = checks.check_alert_log("OperationalError")
    assert "OperationalError" in found.message


def test_log_events_put_errors_first() -> None:
    events = [LogEvent("w", "warning", 9, "a=1"), LogEvent("e", "error", 1, "")]
    found = checks.check_log_events(events)
    assert [(f.key, f.severity) for f in found] == [("log:e", WARNING), ("log:w", INFO)]
    assert found[1].message == "Logged 9x as warning: w (a=1)"


def test_ingest_problems_are_critical() -> None:
    found = checks.check_late({}, NOW) + checks.check_stuck([run("running", 4 * HOUR)], NOW)
    assert {f.key.split(":")[0] for f in found if f.severity == CRITICAL} == {"late", "stuck"}
