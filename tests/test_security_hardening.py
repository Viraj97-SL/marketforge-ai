"""
Security hardening tests (post Railway-incident, Nov 2026).

Covers:
  - CORS origin resolution: no silent "*" fallback in production
  - CORS behaviour: unlisted origins get no Access-Control-Allow-Origin header
  - Production config validation: missing secrets are reported
  - RateLimiter fail-closed behaviour when Redis is unavailable
  - Rate-limit middleware: LLM endpoints fail closed, market endpoints stay open
  - structlog secret redaction processor
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parent.parent


# ── CORS origin resolution ────────────────────────────────────────────────────

class TestResolveAllowedOrigins:
    def test_parses_comma_separated_list(self):
        from api.security import resolve_allowed_origins
        origins = resolve_allowed_origins(" https://a.com , https://b.com ,", is_production=True)
        assert origins == ["https://a.com", "https://b.com"]

    def test_production_without_origins_raises(self):
        from api.security import resolve_allowed_origins
        with pytest.raises(RuntimeError, match="ALLOWED_ORIGINS"):
            resolve_allowed_origins("", is_production=True)

    def test_production_rejects_wildcard(self):
        from api.security import resolve_allowed_origins
        with pytest.raises(RuntimeError, match="wildcard"):
            resolve_allowed_origins("*", is_production=True)

    def test_development_without_origins_allows_all(self):
        from api.security import resolve_allowed_origins
        assert resolve_allowed_origins("", is_production=False) == ["*"]


# ── Production config validation ──────────────────────────────────────────────

class TestMissingProductionSecrets:
    def test_reports_missing_and_blank_vars(self):
        from api.security import missing_production_secrets
        env = {"DATABASE_URL": "postgresql://x", "REDIS_URL": "  ", "ALLOWED_ORIGINS": "https://a.com"}
        assert missing_production_secrets(env) == ["REDIS_URL", "GEMINI_API_KEY"]

    def test_all_present_returns_empty(self):
        from api.security import REQUIRED_PRODUCTION_ENV, missing_production_secrets
        env = {name: "set" for name in REQUIRED_PRODUCTION_ENV}
        assert missing_production_secrets(env) == []


# ── CORS behaviour on the real app (subprocess = isolated production import) ──

_CORS_PROBE = """
import json
from fastapi.testclient import TestClient
from api.main import app
c = TestClient(app)   # no context manager: skip lifespan (SBERT warm-up, DB init)
out = {}
for origin in ("https://marketforge.digital", "https://evil.example"):
    pre = c.options(
        "/api/v1/career/analyse",
        headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
    )
    out[origin] = pre.headers.get("access-control-allow-origin")
print(json.dumps(out))
"""


def _run_cors_probe(extra_env: dict[str, str]) -> subprocess.CompletedProcess:
    env = {**os.environ, "ENVIRONMENT": "production", **extra_env}
    return subprocess.run(
        [sys.executable, "-c", _CORS_PROBE],
        cwd=REPO_ROOT, env=env, capture_output=True, text=True, timeout=180,
    )


class TestCorsOnApp:
    def test_only_allowed_origin_gets_cors_header(self):
        proc = _run_cors_probe({"ALLOWED_ORIGINS": "https://marketforge.digital"})
        assert proc.returncode == 0, proc.stderr[-2000:]
        result = json.loads(proc.stdout.strip().splitlines()[-1])
        assert result["https://marketforge.digital"] == "https://marketforge.digital"
        assert result["https://evil.example"] is None

    def test_production_import_fails_without_allowed_origins(self):
        proc = _run_cors_probe({"ALLOWED_ORIGINS": ""})
        assert proc.returncode != 0
        assert "ALLOWED_ORIGINS" in proc.stderr


# ── RateLimiter fail-closed ───────────────────────────────────────────────────

class _BrokenRedis:
    def pipeline(self):
        raise ConnectionError("redis down")


@pytest.fixture
def fresh_limiter(monkeypatch):
    from marketforge.memory import redis_cache
    monkeypatch.setattr(redis_cache.RateLimiter, "_fallback", {})
    return redis_cache


class TestRateLimiterFailClosed:
    def test_fail_closed_denies_in_production_when_redis_missing(self, fresh_limiter, monkeypatch):
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: None)
        monkeypatch.setattr(fresh_limiter.settings, "environment", "production")
        assert fresh_limiter.RateLimiter().is_allowed(
            "k", limit=5, window_seconds=60, fail_closed=True
        ) is False

    def test_fail_closed_denies_in_production_when_redis_errors(self, fresh_limiter, monkeypatch):
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: _BrokenRedis())
        monkeypatch.setattr(fresh_limiter.settings, "environment", "production")
        assert fresh_limiter.RateLimiter().is_allowed(
            "k", limit=5, window_seconds=60, fail_closed=True
        ) is False

    def test_fail_closed_uses_local_fallback_in_development(self, fresh_limiter, monkeypatch):
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: None)
        monkeypatch.setattr(fresh_limiter.settings, "environment", "development")
        assert fresh_limiter.RateLimiter().is_allowed(
            "k", limit=5, window_seconds=60, fail_closed=True
        ) is True

    def test_fail_open_default_uses_local_fallback_in_production(self, fresh_limiter, monkeypatch):
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: None)
        monkeypatch.setattr(fresh_limiter.settings, "environment", "production")
        limiter = fresh_limiter.RateLimiter()
        assert limiter.is_allowed("k", limit=1, window_seconds=60) is True
        assert limiter.is_allowed("k", limit=1, window_seconds=60) is False


# ── Rate-limit middleware wiring ──────────────────────────────────────────────

class TestRateLimitMiddlewareFailClosed:
    @pytest.fixture
    def prod_client_without_redis(self, fresh_limiter, monkeypatch):
        from fastapi.testclient import TestClient

        from api.main import app
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: None)
        monkeypatch.setattr(fresh_limiter.settings, "environment", "production")
        return TestClient(app)

    def test_career_endpoint_returns_429_when_redis_down(self, prod_client_without_redis):
        resp = prod_client_without_redis.post(
            "/api/v1/career/analyse",
            json={"skills": ["python"], "target_role": "ml_engineer"},
        )
        assert resp.status_code == 429

    def test_cv_endpoint_returns_429_when_redis_down(self, prod_client_without_redis):
        resp = prod_client_without_redis.post(
            "/api/v1/career/cv-analyse",
            files={"cv_file": ("cv.pdf", b"%PDF-1.4", "application/pdf")},
        )
        assert resp.status_code == 429

    def test_market_endpoint_not_blocked_when_redis_down(self, prod_client_without_redis):
        resp = prod_client_without_redis.get("/api/v1/market/snapshot")
        assert resp.status_code != 429


# ── Log redaction ─────────────────────────────────────────────────────────────

class TestRedactSecrets:
    def test_redacts_secret_named_fields(self):
        from marketforge.utils.logger import redact_secrets
        event = {
            "event": "x",
            "api_key": "AIzaSyREAL",
            "GEMINI_API_KEY": "AIzaSyREAL",
            "smtp_password": "hunter2",
            "session_token": "abc",
            "authorization": "Bearer t",
            "client_secret": "s",
        }
        out = redact_secrets(None, "info", event)
        for field in event.keys() - {"event"}:
            assert out[field] == "[REDACTED]", field

    def test_redacts_adzuna_credentials(self) -> None:
        from marketforge.utils.logger import redact_secrets
        event = {
            "event": "GET https://api.adzuna.com/v1/jobs?app_id=ID123&app_key=KEY456&what=ml",
            "adzuna_app_id": "ID123", "APP_KEY": "KEY456",
            "error": "{'app_id': 'ID123', 'app_key': 'KEY456', 'what': 'ml'}",
            "line": "ADZUNA_APP_KEY=KEY456",
        }
        out = redact_secrets(None, "info", event)
        assert "ID123" not in str(out) and "KEY456" not in str(out)
        assert "&what=ml" in out["event"] and "'what': 'ml'" in out["error"]

    def test_keeps_non_secret_fields(self):
        from marketforge.utils.logger import redact_secrets
        event = {
            "event": "x", "key": "cache:abc", "tokens_used": 1200,
            "cache_key": "k", "skill": "python",
        }
        assert redact_secrets(None, "info", dict(event)) == event

    def test_masks_credentials_inside_urls(self):
        from marketforge.utils.logger import redact_secrets
        event = {
            "event": "db",
            "url": "postgresql://user:s3cret@host:5432/db",
            "error": "redis://:pw@h:6379 refused",
        }
        out = redact_secrets(None, "info", event)
        assert "s3cret" not in out["url"] and out["url"].startswith("postgresql://user:")
        assert "pw@" not in out["error"]

    def test_does_not_mutate_input(self):
        from marketforge.utils.logger import redact_secrets
        event = {"event": "x", "api_key": "real"}
        redact_secrets(None, "info", event)
        assert event["api_key"] == "real"

    def test_masks_query_param_keys_and_bearer_tokens_in_any_string(self):
        from marketforge.utils.logger import redact_secrets
        event = {
            "event": "GET https://generativelanguage.googleapis.com/v1/models?key=AIzaSyREAL&alt=sse",
            "error": "401 for Authorization: Bearer abc.def.ghi",
        }
        out = redact_secrets(None, "info", event)
        assert "AIzaSyREAL" not in out["event"] and "&alt=sse" in out["event"]
        assert "abc.def.ghi" not in out["error"]

    def test_recurses_into_nested_containers(self):
        from marketforge.utils.logger import redact_secrets
        event = {"event": "x", "ctx": {"api_key": "real", "urls": ["redis://:pw@h:6379"]}}
        out = redact_secrets(None, "info", event)
        assert out["ctx"]["api_key"] == "[REDACTED]"
        assert "pw@" not in out["ctx"]["urls"][0]

    def test_exception_traceback_is_redacted_end_to_end(self, capsys):
        import structlog
        from marketforge.utils.logger import setup_logging
        setup_logging()
        try:
            raise ConnectionError("failed GET https://api.example/v1?key=AIzaSyLEAKED")
        except ConnectionError:
            structlog.get_logger("t").exception("call.failed")
        assert "AIzaSyLEAKED" not in capsys.readouterr().out


class TestOriginNormalisation:
    def test_strips_trailing_slash(self):
        from api.security import resolve_allowed_origins
        assert resolve_allowed_origins("https://a.com/", is_production=True) == ["https://a.com"]

    def test_production_rejects_plain_http(self):
        from api.security import resolve_allowed_origins
        with pytest.raises(RuntimeError, match="https"):
            resolve_allowed_origins("http://a.com", is_production=True)


class TestRateLimitResponseCarriesCors:
    def test_429_includes_cors_header_for_allowed_origin(self, fresh_limiter, monkeypatch):
        from fastapi.testclient import TestClient
        from api.main import app
        monkeypatch.setattr(fresh_limiter, "get_redis", lambda: None)
        monkeypatch.setattr(fresh_limiter.settings, "environment", "production")
        resp = TestClient(app).post(
            "/api/v1/career/analyse",
            json={"skills": ["python"], "target_role": "ml_engineer"},
            headers={"Origin": "http://localhost:3000"},
        )
        assert resp.status_code == 429
        # dev import → allow-list is "*", so the request origin is echoed back
        assert resp.headers.get("access-control-allow-origin") in ("*", "http://localhost:3000")
