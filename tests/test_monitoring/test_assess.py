"""SPEC-006 AC-5 and AC-8: every fault is found in a real database, on both dialects."""

from __future__ import annotations

import json
from collections.abc import Callable
from datetime import timedelta

import pytest

from marketforge.memory.postgres import PipelineRunStore
from marketforge.monitoring.assess import CHECKS, assess
from marketforge.monitoring.schedule import last_success_times
from tests.test_monitoring.conftest import NOW, Database

DAY = timedelta(days=1)


def found_keys() -> set[str]:
    return {f.key for f in assess(NOW).findings}


def test_healthy_data_has_no_findings_and_every_check_was_made(db: Database) -> None:
    db.fill_healthy()
    result = assess(NOW)
    assert result.findings == ()
    assert set(CHECKS) <= result.judged


def _zero_jobs(db: Database) -> None:
    report = {"status": "empty", "reason": "", "count": 0, "last_run": NOW.isoformat()}
    state = json.dumps({"source_health": {"reed": report}})
    db.run(f"UPDATE {db.prefix}agent_state SET adaptive_params = '{state}'")


def _blocked(db: Database) -> None:
    report = {"status": "blocked", "reason": "HTTP 403", "count": 0, "last_run": NOW.isoformat()}
    state = json.dumps({"source_health": {"x": report}, "source_yields": {"x": [50, 50, 50, 0]}})
    db.run(f"UPDATE {db.prefix}agent_state SET adaptive_params = '{state}'")


FAULTS: dict[str, Callable[[Database], object]] = {
    "late:retrain": lambda db: db.run(
        f"DELETE FROM {db.prefix}pipeline_runs WHERE dag_name = 'worker_retrain'"
    ),
    f"stuck:ingest-{NOW - 2 * DAY:%Y%m%d%H%M}": lambda db: db.add_run(
        "ingest", NOW - 2 * DAY, "running"
    ),
    "failed:analysis": lambda db: db.add_run("analysis", NOW, "failed", errors='["KeyError"]'),
    "source:x": _blocked,
    "drop:x": _blocked,
    "collection:zero": _zero_jobs,
    "skills:missing": lambda db: db.add_jobs(20, with_skills=False, prefix="n"),
    "snapshot:missing": lambda db: db.run(f"DELETE FROM {db.prefix}weekly_snapshots"),
    "snapshot:collapsed": lambda db: db.run(
        f"UPDATE {db.prefix}weekly_snapshots SET job_count = 3 WHERE snapshot_id = 1"
    ),
    "llm:budget": lambda db: db.run(f"UPDATE {db.prefix}pipeline_runs SET llm_cost_usd = 2.1"),
    "external:sponsor register": lambda db: db.run(
        f"DELETE FROM {db.prefix}external_sponsor_matches"
    ),
}


@pytest.mark.parametrize("key", FAULTS)
def test_each_fault_is_found(db: Database, key: str) -> None:
    db.fill_healthy()
    FAULTS[key](db)
    assert key in found_keys()


def test_skills_guessed_from_the_role_do_not_count(db: Database) -> None:
    db.fill_healthy()
    db.run(f"UPDATE {db.prefix}job_skills SET extraction_method = 'role_inference'")
    assert "skills:missing" in found_keys()


def test_yearly_salaries_are_current_while_their_agent_says_so(db: Database) -> None:
    db.fill_healthy()
    old = (NOW - 200 * DAY).isoformat()
    db.run(f"UPDATE {db.prefix}external_ashe_salary SET fetched_at = '{old}'")
    assert "external:ONS ASHE salaries" in found_keys()
    db.insert(
        "agent_state",
        agent_id="ashe_salary_benchmark_v1",
        department="research",
        last_run_at=NOW - DAY,
        reflection_log='[{"quality": "good"}]',
    )
    assert found_keys() == set()
    db.run(f'UPDATE {db.prefix}agent_state SET reflection_log = \'[{{"quality": "poor"}}]\'')
    assert "external:ONS ASHE salaries" in found_keys()


def test_a_missing_table_is_reported_and_stops_no_other_check(db: Database) -> None:
    db.fill_healthy()
    FAULTS["llm:budget"](db)
    db.drop("alert_log")
    result = assess(NOW)
    assert {f.key for f in result.findings} == {"alert_log:write", "llm:budget"}
    db.drop("weekly_snapshots")
    result = assess(NOW)
    assert "check-snapshot:error" in {f.key for f in result.findings}
    assert "snapshot" not in result.judged


def test_the_write_test_leaves_nothing_behind(db: Database) -> None:
    assess(NOW)
    assert db.rows("alert_log") == []


@pytest.mark.usefixtures("broken_db")
def test_database_down_is_one_finding_without_its_address() -> None:
    result = assess(NOW)
    assert [f.key for f in result.findings] == ["database:down"]
    assert "ConnectionError" in result.findings[0].message
    assert "hunter2" not in result.findings[0].message


def test_last_success_ignores_failed_runs_and_knows_the_old_name(db: Database) -> None:
    db.insert(
        "pipeline_runs",
        run_id="a",
        dag_name="dag_ingest_primary",
        status="success",
        started_at=NOW - DAY,
    )
    db.add_run("ingest", NOW, "failed")
    last = last_success_times(NOW)
    assert last == {
        "ingest": NOW - DAY,
        "analysis": None,
        "retrain": None,
        "external_stats": None,
        "research": None,
    }


def test_a_run_in_progress_has_no_end_time(db: Database) -> None:
    """Otherwise /health takes a run that was killed halfway for fresh data."""
    store = PipelineRunStore()
    store.start("r", "worker_ingest")
    store.finish("r", "running", jobs_scraped=5)
    assert db.rows("pipeline_runs", "completed_at, jobs_scraped") == [
        {"completed_at": None, "jobs_scraped": 5}
    ]
    store.finish("r", "success")
    assert db.rows("pipeline_runs", "completed_at")[0]["completed_at"]
