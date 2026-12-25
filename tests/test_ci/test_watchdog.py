"""SPEC-006 FR-10: the check from outside Railway. No test opens a connection."""

from __future__ import annotations

import http.client
import io
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from email.message import Message
from pathlib import Path
from typing import Any

import pytest

from marketforge.monitoring.schedule import SCHEDULE
from scripts.ci import watchdog as wd

NOW = datetime(2026, 12, 24, 12, tzinfo=UTC)  # Thursday, five hours after ingest starts
HOUR = timedelta(hours=1)
TOKEN = "123456789:TEST-not-a-real-token"
GOOD: dict[str, Any] = {
    "/health": {"status": "healthy", "last_ingestion": "2026-12-24 07:41:12.5+00:00"},
    "/market/snapshot": {"job_count": 900, "computed_at": "2026-12-24T07:40:00"},
    "/jobs?page=1&page_size=1": {"jobs": [{"title": "<b>*x*"}], "total": 2418},
}


def http_error(code: int, body: str = "") -> urllib.error.HTTPError:
    url = f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    return urllib.error.HTTPError(url, code, url, Message(), io.BytesIO(body.encode()))


def site(**changes: Any) -> wd.Fetch:
    """A healthy system, with some replies changed. An exception is raised."""
    names = {
        "health": "/health",
        "snapshot": "/market/snapshot",
        "jobs": "/jobs?page=1&page_size=1",
    }

    def get(url: str) -> bytes:
        if url == wd.SITE:
            reply = changes.get("site", b"<html>")
        else:
            path = url.removeprefix(wd.API)
            name = next(k for k, v in names.items() if v == path)
            reply = changes.get(name, GOOD[path])
        if isinstance(reply, Exception):
            raise reply
        return reply if isinstance(reply, bytes) else json.dumps(reply).encode()

    return get


def test_healthy_system_has_no_problems() -> None:
    assert wd.find_problems(site(), NOW) == {}


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"health": http_error(502)}, {"health-down"}),
        ({"health": urllib.error.URLError(TimeoutError())}, {"health-down"}),
        ({"health": b"<html>"}, {"health-down"}),
        ({"health": b"[]"}, {"health-down"}),
        ({"health": {"status": "degraded", "last_ingestion": None}}, {"database"}),
        ({"health": {"status": "stale", "last_ingestion": None}}, {"ingestion"}),
        ({"health": {"status": "x", "last_ingestion": "2026-12-22T07:40:00"}}, {"ingestion"}),
        ({"snapshot": http_error(404)}, {"snapshot-down"}),
        ({"snapshot": {"job_count": 0, "computed_at": ""}}, {"snapshot"}),
        ({"snapshot": {"job_count": 9, "computed_at": "2026-12-22T07:40:00"}}, {"snapshot"}),
        ({"snapshot": {"job_count": 9, "computed_at": "?"}}, {"snapshot"}),
        ({"jobs": {"jobs": [], "total": 0}}, {"jobs"}),
        ({"site": http_error(500)}, {"site-down"}),
        ({"site": b" "}, {"site-down"}),
        ({"site": http.client.IncompleteRead(b"")}, {"site-down"}),
    ],
)
def test_each_fault_is_found(changes: dict[str, Any], expected: set[str]) -> None:
    assert wd.find_problems(site(**changes), NOW).keys() == expected


@pytest.mark.parametrize(
    ("now", "due"),
    [
        (datetime(2026, 12, 28, 12, tzinfo=UTC), 24),  # Monday: Thursday's data is fine
        (datetime(2026, 12, 29, 9, 59, tzinfo=UTC), 24),  # Tuesday, within the grace
        (datetime(2026, 12, 29, 10, tzinfo=UTC), 29),
    ],
)
def test_the_gap_from_thursday_to_tuesday_is_allowed(now: datetime, due: int) -> None:
    assert wd.last_ingest_due(now) == datetime(2026, 12, due, 7, tzinfo=UTC)


def test_schedule_matches_the_package() -> None:
    ingest = SCHEDULE["ingest"]
    assert set(wd.INGEST_WEEKDAYS) == ingest.weekdays
    assert (ingest.at.hour, ingest.at.minute, ingest.grace) == (wd.INGEST_HOUR, 0, wd.GRACE)


class TestMain:
    @pytest.fixture(autouse=True)
    def _setup(self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
        self.state = tmp_path / "state.json"
        self.sent: list[str] = []
        self.accepts = True
        monkeypatch.delenv("WATCHDOG_REPORT_OK", raising=False)

        def record(text: str) -> bool:
            self.sent.append(text)
            return self.accepts

        monkeypatch.setattr(wd, "send", record)

    def check(self, at: datetime = NOW, **changes: Any) -> int:
        return wd.main([str(self.state)], site(**changes), at)

    def test_alerts_at_once_then_daily_then_recovered(self) -> None:
        down = {"site": http_error(500)}
        for hour in range(26):
            assert self.check(NOW + hour * HOUR, **down) == 0
        assert len(self.sent) == 2
        assert "HTTP 500" in self.sent[0]
        self.sent.clear()
        for hour in (26, 27):
            assert self.check(NOW + hour * HOUR) == 0
        assert self.sent == ["MarketForge watchdog\n\n\u2705 Recovered: site-down."]

    def test_a_second_problem_does_not_wait_for_the_first(self) -> None:
        self.check(site=http_error(500))
        self.check(NOW + HOUR, site=http_error(500), jobs=http_error(500))
        assert "/jobs" in self.sent[1] and "website" not in self.sent[1]

    def test_undelivered_alert_fails_the_job_and_is_sent_again(self) -> None:
        self.accepts = False
        assert self.check(site=http_error(500)) == 1
        self.accepts = True
        assert self.check(NOW + HOUR, site=http_error(500)) == 0
        assert len(self.sent) == 2

    def test_silent_when_healthy_unless_started_by_hand(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        assert self.check() == 0
        assert self.sent == []
        monkeypatch.setenv("WATCHDOG_REPORT_OK", "true")
        assert self.check() == 0
        assert self.sent == ["MarketForge watchdog: all is well."]

    @pytest.mark.parametrize("content", ["", "[]", '{"a": 1}', '{"a": "x"}', "null"])
    def test_a_damaged_state_file_means_alert_again(self, content: str) -> None:
        self.state.write_text(content)
        assert self.check(site=http_error(500)) == 0
        assert len(self.sent) == 1


class TestNetwork:
    @pytest.fixture(autouse=True)
    def _setup(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.waits: list[float] = []
        self.requests: list[urllib.request.Request] = []
        self.replies: list[bytes | Exception] = []
        monkeypatch.setattr(wd.time, "sleep", self.waits.append)
        monkeypatch.setattr(wd.urllib.request, "urlopen", self.open)
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
        monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")

    def open(self, request: urllib.request.Request, timeout: float) -> io.BytesIO:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return io.BytesIO(reply)

    def test_fetch_survives_two_failures(self) -> None:
        self.replies = [http_error(502), TimeoutError(), b"ok"]
        assert wd.fetch("https://x.test") == b"ok"
        assert len(self.waits) == 2

    def test_fetch_gives_up_after_three(self) -> None:
        self.replies = [http_error(502)] * 3
        with pytest.raises(urllib.error.HTTPError):
            wd.fetch("https://x.test")

    def test_message_is_plain_text(self) -> None:
        self.replies = [b'{"ok": true}']
        assert wd.send("*x* <b>")
        body = json.loads(self.requests[0].data)  # type: ignore[arg-type]
        assert body["text"] == "*x* <b>"
        assert "parse_mode" not in body

    @pytest.mark.parametrize(
        ("first", "wait", "tries"),
        [
            (lambda: http_error(429, '{"parameters": {"retry_after": 7}}'), [7], 2),
            (lambda: http_error(429, '{"parameters": {"retry_after": 900}}'), [], 1),
            (lambda: http_error(429, "<html>"), [], 1),
            (lambda: http_error(500), [wd.RETRY_DELAY_S], 2),
            (lambda: urllib.error.URLError(f"no route to bot{TOKEN}"), [wd.RETRY_DELAY_S], 2),
            (lambda: http_error(401), [], 1),
            (lambda: b'{"ok": false}', [wd.RETRY_DELAY_S], 2),
        ],
    )
    def test_retry_and_no_token_in_the_public_log(
        self,
        first: Callable[[], bytes | Exception],
        wait: list[float],
        tries: int,
        capsys: pytest.CaptureFixture[str],
    ) -> None:
        self.replies = [first(), first()]
        assert not wd.send("x")
        assert self.waits == wait
        assert len(self.requests) == tries
        output = capsys.readouterr().out
        assert "::error::" in output
        assert "TEST-not" not in output

    def test_without_secrets_the_job_fails_visibly(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
    ) -> None:
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "")
        assert wd.main([str(tmp_path / "s")], site(site=http_error(500)), NOW) == 1
        output = capsys.readouterr().out
        assert "::warning title=site-down::" in output
        assert "::error::Add the secrets" in output
