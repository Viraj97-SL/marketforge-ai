"""SPEC-006 FR-1 and FR-2: plain, short, at most one retry, and no token anywhere."""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from marketforge.monitoring import telegram
from marketforge.utils.logger import redact_secrets, redact_text
from tests.test_monitoring.conftest import TOKEN

pytestmark = pytest.mark.usefixtures("configured", "plain_logging")

Reply = Callable[[httpx.Request], httpx.Response]


class FakeTelegram:
    def __init__(self, *replies: httpx.Response | Exception) -> None:
        self.replies = list(replies)
        self.requests: list[httpx.Request] = []
        self.waits: list[float] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def send(self, message: str) -> bool:
        return telegram.send_message(
            message, transport=httpx.MockTransport(self), sleep=self.waits.append
        )

    @property
    def body(self) -> dict[str, object]:
        return json.loads(self.requests[-1].content)


def ok() -> httpx.Response:
    return httpx.Response(200, json={"ok": True})


def test_sends_plain_text_without_a_parse_mode_or_preview() -> None:
    title = "*ML* _Eng_ <b>x</b> [a](http://evil.test) & `rm`"
    fake = FakeTelegram(ok())
    assert fake.send(title)
    assert fake.body == {
        "chat_id": "42",
        "text": title,
        "link_preview_options": {"is_disabled": True},
    }
    assert str(fake.requests[0].url) == f"https://api.telegram.org/bot{TOKEN}/sendMessage"


@pytest.mark.parametrize("character", ["x", "\N{LARGE RED CIRCLE}"])
def test_long_message_is_cut_to_the_limit_telegram_counts(character: str) -> None:
    fake = FakeTelegram(ok())
    assert fake.send(character * 10_000)
    text = str(fake.body["text"])
    assert 4_000 < len(text.encode("utf-16-le")) / 2 <= 4_096
    assert text.endswith("[cut]")


def test_text_that_is_not_valid_unicode_is_still_sent() -> None:
    fake = FakeTelegram(ok())
    assert fake.send("bad \ud800 text\x00")
    assert fake.body["text"] == "bad ? text"


def test_429_waits_as_long_as_asked_then_retries_once() -> None:
    limited = httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 7}})
    fake = FakeTelegram(limited, ok())
    assert fake.send("x")
    assert fake.waits == [7]


@pytest.mark.parametrize("wait", [3_600, "soon", None, -1, True])
def test_429_with_a_long_or_odd_wait_is_not_retried_early(wait: object) -> None:
    reply = httpx.Response(429, json={"ok": False, "parameters": {"retry_after": wait}})
    fake = FakeTelegram(reply)
    assert not fake.send("x")
    assert fake.waits == []


@pytest.mark.parametrize(
    "failure",
    [
        httpx.Response(500, text="<html>oops"),
        httpx.Response(200, text="not json"),
        httpx.ConnectTimeout("t"),
    ],
)
def test_gives_up_after_one_retry_without_raising(
    failure: httpx.Response | Exception,
) -> None:
    fake = FakeTelegram(failure, failure)
    assert not fake.send("x")
    assert len(fake.requests) == 2


def test_wrong_chat_is_not_retried() -> None:
    fake = FakeTelegram(httpx.Response(400, json={"ok": False, "description": "chat not found"}))
    assert not fake.send("x")
    assert len(fake.requests) == 1


def test_token_in_an_exception_is_never_logged(capsys: pytest.CaptureFixture[str]) -> None:
    error = httpx.ConnectError(f"failed for https://api.telegram.org/bot{TOKEN}/sendMessage")
    FakeTelegram(error, error).send("x")
    output = capsys.readouterr().out
    assert "telegram.not_sent" in output
    assert "ConnectError" in output
    assert TOKEN not in output


def test_token_in_the_message_itself_is_removed() -> None:
    fake = FakeTelegram(ok())
    fake.send(f"token {TOKEN} and https://x.test/?key=AIzaLEAK")
    assert TOKEN not in str(fake.body["text"])
    assert "AIzaLEAK" not in str(fake.body["text"])


def test_token_that_breaks_the_address_does_not_raise(monkeypatch: pytest.MonkeyPatch) -> None:
    from pydantic import SecretStr

    from marketforge.config.settings import settings

    monkeypatch.setattr(settings.monitoring, "telegram_bot_token", SecretStr("a\x00b\nc"))
    assert not FakeTelegram(ok(), ok()).send("x")


def test_blank_message_is_not_sent() -> None:
    fake = FakeTelegram()
    assert not fake.send(" \n")
    assert fake.requests == []


@pytest.mark.parametrize("missing", ["telegram_bot_token", "telegram_chat_id"])
def test_missing_setting_sends_nothing_and_logs_once(
    missing: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    from pydantic import SecretStr

    from marketforge.config.settings import settings

    empty = SecretStr("") if missing == "telegram_bot_token" else " "
    monkeypatch.setattr(settings.monitoring, missing, empty)
    telegram.log_not_configured.cache_clear()
    fake = FakeTelegram()
    assert not fake.send("x")
    assert not fake.send("y")
    assert fake.requests == []
    assert capsys.readouterr().out.count("telegram.not_configured") == 1


def test_settings_do_not_print_the_token() -> None:
    from marketforge.config.settings import settings

    assert TOKEN not in repr(settings)


@pytest.mark.parametrize("separator", [":", "%3A", "%3a"])
def test_log_redactor_masks_the_token_in_an_address(separator: str) -> None:
    token = f"123456789{separator}TEST-not_a-real-token"
    event = {"event": "x", "error": f"POST https://api.telegram.org/bot{token}/sendMessage failed"}
    error = redact_secrets(None, "info", event)["error"]
    assert error == "POST https://api.telegram.org/bot[REDACTED]/sendMessage failed"


def test_log_redactor_leaves_ordinary_paths_alone() -> None:
    path = "https://x.test/bottles/12:30/robots.txt"
    assert redact_text(path) == path
