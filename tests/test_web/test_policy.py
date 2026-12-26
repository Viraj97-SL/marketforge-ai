"""SPEC-005: every route has a rate limit and an access rule, and both are applied."""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from starlette.types import Message, Scope

import api.main as main
from marketforge.config.settings import settings
from marketforge.memory import redis_cache
from marketforge.web.policy import ROUTES, Access, Limit, policy_for

CV_URL = "/api/v1/career/cv-analyse"


def undeclared(app: FastAPI) -> set[str]:
    return {getattr(route, "path", str(route)) for route in app.routes} - set(ROUTES)


def test_every_route_is_declared() -> None:
    """A new route needs an entry in marketforge.web.policy.ROUTES."""
    assert undeclared(main.app) == set()


def test_a_route_without_a_declaration_is_found() -> None:
    app = FastAPI(openapi_url=None)
    app.add_api_route("/api/v1/new", lambda: {})
    assert undeclared(app) == {"/api/v1/new"}


def test_every_declaration_belongs_to_a_route() -> None:
    assert set(ROUTES) == {getattr(route, "path", "") for route in main.app.routes}


@pytest.mark.parametrize(
    ("path", "limits"),
    [
        ("/api/v1/health", (Limit(60, 60),)),
        ("/api/v1/market/skills", (Limit(100, 60),)),
        ("/api/v1/jobs", (Limit(60, 60),)),
        ("/mcp", (Limit(300, 60),)),
        ("/api/v1/career/analyse", (Limit(5, 60), Limit(20, 86_400))),
        (CV_URL, (Limit(3, 3_600),)),
        ("/metrics", (Limit(10, 60),)),
        ("/no-such-page", (Limit(100, 60),)),
    ],
)
def test_default_limits(path: str, limits: tuple[Limit, ...]) -> None:
    assert policy_for(path).limits == limits


def test_access_rules() -> None:
    assert policy_for("/metrics").access is Access.TOKEN
    assert policy_for("/openapi.json").access is Access.DEVELOPMENT
    assert policy_for("/api/v1/jobs").access is Access.PUBLIC


def test_limits_come_from_settings(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.api, "rate_jobs_per_minute", 2)
    replies = [client.get("/api/v1/jobs") for _ in range(3)]
    assert [reply.status_code for reply in replies] == [200, 200, 429]
    assert replies[-1].headers["retry-after"] == "60"
    assert client.get("/api/v1/market/roles").status_code == 200  # counted separately


def test_addresses_are_counted_separately(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings.api, "rate_health_per_minute", 1)

    def health(forwarded: str) -> int:
        headers = {"X-Forwarded-For": forwarded}
        return client.get("/api/v1/health", headers=headers).status_code

    assert health("203.0.113.1") == 200
    assert health("203.0.113.2") == 200
    # The last entry is the caller, whatever stands before it
    assert health("198.51.100.7, 203.0.113.1") == 429


def test_daily_limit_applies_after_the_minute_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from marketforge.web.policy import exceeded_limit

    counts: dict[str, int] = {}

    class Counter:
        def is_allowed(self, key: str, limit: int, window_seconds: int, fail_closed: bool) -> bool:
            assert fail_closed
            if key.startswith("career:60:"):
                return True
            counts[key] = counts.get(key, 0) + 1
            return counts[key] <= limit

    policy = policy_for("/api/v1/career/analyse")
    results = [exceeded_limit(Counter(), policy, "x") for _ in range(21)]
    assert results == [None] * 20 + [Limit(20, 86_400)]


async def test_cv_limit_is_applied_before_the_upload_is_read(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main.limiter, "is_allowed", lambda *_a, **_k: False)
    sent: list[Message] = []

    async def receive() -> Message:
        raise AssertionError("the body was read")

    async def send(message: Message) -> None:
        sent.append(message)

    scope: Scope = {
        "type": "http",
        "http_version": "1.1",
        "method": "POST",
        "scheme": "https",
        "path": CV_URL,
        "raw_path": CV_URL.encode(),
        "query_string": b"consent=true",
        "headers": [(b"content-type", b"multipart/form-data; boundary=x")],
        "client": ("203.0.113.9", 1),
        "server": ("test", 443),
    }
    await main.app(scope, receive, send)
    assert sent[0]["status"] == 429


def test_counters_hold_no_plain_address(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    client.get("/api/v1/health", headers={"X-Forwarded-For": "203.0.113.77"})
    keys = list(redis_cache.RateLimiter._fallback)
    assert len(keys) == 1
    assert "203.0.113.77" not in keys[0]


# ── Health ────────────────────────────────────────────────────────────────────


def test_health_is_reused_for_ten_seconds(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = [1_000.0]
    reads: list[Any] = []
    read = main._read_health
    monkeypatch.setattr("marketforge.web.cached_value.time.monotonic", lambda: now[0])
    monkeypatch.setattr(main, "_read_health", lambda: reads.append(1) or read())
    first = client.get("/api/v1/health").json()
    now[0] += 9
    assert client.get("/api/v1/health").json() == first
    assert len(reads) == 1
    now[0] += 1
    client.get("/api/v1/health")
    assert len(reads) == 2
    assert set(first) == {
        "status",
        "last_ingestion",
        "data_freshness_h",
        "jobs_total",
        "version",
    }


# ── Metrics and API description ───────────────────────────────────────────────


@pytest.mark.parametrize(
    ("token", "header", "status"),
    [
        ("", None, 404),
        ("", "Bearer ", 404),
        ("  ", "Bearer   ", 404),
        ("t0ken", None, 404),
        ("t0ken", "Bearer wrong", 404),
        ("t0ken", "Bearer t0ken\u00e9".encode().decode("latin-1"), 404),
        ("t0ken", "t0ken", 404),
        ("t0ken", "Bearer t0ken", 200),
    ],
)
def test_metrics_need_the_token(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    token: str,
    header: str | None,
    status: int,
) -> None:
    monkeypatch.setattr(settings.api, "metrics_token", token)
    headers = {"Authorization": header.encode("latin-1")} if header else {}
    reply = client.get("/metrics", headers=headers)
    assert reply.status_code == status
    assert reply.headers["cache-control"] == "no-store"
    if status == 404:
        same = client.get("/no-such-page").json()
        assert {**reply.json(), "request_id": ""} == {**same, "request_id": ""}
