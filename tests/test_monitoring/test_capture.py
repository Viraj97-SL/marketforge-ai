"""SPEC-006 FR-3: swallowed exceptions that were logged are counted during a run."""

from __future__ import annotations

import asyncio
import subprocess
import sys
import threading
from collections.abc import Callable

import pytest
import structlog

from marketforge.config.settings import settings
from marketforge.monitoring.capture import capture_logs, capture_problems

pytestmark = pytest.mark.usefixtures("plain_logging")


def log() -> structlog.stdlib.BoundLogger:
    return structlog.get_logger("t")


def test_counts_by_event_name_with_the_first_sample() -> None:
    with capture_logs() as captured:
        log().warning("fetch.failed", error="first", agent="reed")
        log().warning("fetch.failed", error="second")
        log().error("save.failed")
        log().critical("all.lost")
        log().info("fine")
    events = {e.name: e for e in captured.events}
    assert set(events) == {"fetch.failed", "save.failed", "all.lost"}
    assert (events["fetch.failed"].count, events["fetch.failed"].level) == (2, "warning")
    assert events["fetch.failed"].sample == "error=first agent=reed"


def test_nothing_is_captured_outside_a_run() -> None:
    with capture_logs() as captured:
        pass
    log().error("late")
    assert captured.events == []


def test_the_worst_level_is_kept() -> None:
    with capture_logs() as captured:
        for level in ("warning", "error", "warning"):
            getattr(log(), level)("x")
    assert captured.events[0].level == "error"


def test_sample_is_redacted_short_and_on_one_line() -> None:
    with capture_logs() as captured:
        try:
            raise ValueError("GET https://x.test/?key=AIzaLEAK\nline two")
        except ValueError as exc:
            log().exception("call.failed", error=str(exc), body="y" * 5_000)
    sample = captured.events[0].sample
    assert "AIzaLEAK" not in sample
    assert "\n" not in sample
    assert len(sample) <= 200


def test_events_from_threads_and_tasks_are_counted() -> None:
    async def task() -> None:
        await asyncio.gather(asyncio.to_thread(log().warning, "from.to_thread"))

    with capture_logs() as captured:
        thread = threading.Thread(target=lambda: log().warning("from.plain_thread"))
        thread.start()
        thread.join()
        asyncio.run(task())
    assert {e.name for e in captured.events} == {"from.to_thread", "from.plain_thread"}


def test_nested_run_keeps_its_own_events() -> None:
    with capture_logs() as outer:
        with capture_logs() as inner:
            log().warning("inside")
        log().warning("outside")
    assert [e.name for e in inner.events] == ["inside"]
    assert [e.name for e in outer.events] == ["outside"]


def test_endless_event_names_do_not_fill_the_memory() -> None:
    with capture_logs() as captured:
        for number in range(1_000):
            log().warning(f"job {number} " + "z" * 500)
    assert len(captured.events) <= 201
    assert sum(e.count for e in captured.events) == 1_000
    assert max(len(e.name) for e in captured.events) <= 80


def test_a_value_that_cannot_be_printed_does_not_break_logging() -> None:
    class Hostile:
        def __str__(self) -> str:
            raise RuntimeError

    with capture_logs():
        event = {"event": "x", "level": "error", "value": Hostile()}
        assert capture_problems(None, "error", event) is event


def test_warnings_count_even_when_only_errors_are_printed(
    plain_logging: Callable[[], None],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(settings, "log_level", "ERROR")
    plain_logging()
    with capture_logs() as captured:
        log().warning("quiet.problem")
        log().error("loud.problem")
    assert {e.name for e in captured.events} == {"quiet.problem", "loud.problem"}
    output = capsys.readouterr().out
    assert "loud.problem" in output
    assert "quiet.problem" not in output


def test_works_with_loggers_cached_before_the_run_and_a_second_setup() -> None:
    """In a new process, because cached loggers cannot be undone."""
    script = """
import structlog
from marketforge.utils.logger import setup_logging
from marketforge.monitoring.capture import capture_logs
log = structlog.get_logger("cached")
setup_logging()
log.warning("before")
with capture_logs() as captured:
    setup_logging()
    log.warning("during")
assert [e.name for e in captured.events] == ["during"], captured.events
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
