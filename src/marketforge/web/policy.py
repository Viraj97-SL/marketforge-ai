"""
MarketForge AI — who may call each API route, and how often.

Every route is declared here. A test fails when the app has a route that is
not. Limits count requests per client address and come from settings.api.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from marketforge.config.settings import settings

_MINUTE = 60
_HOUR = 3_600
_DAY = 86_400


class Access(StrEnum):
    """Who may call a route."""

    PUBLIC = "public"
    TOKEN = "token"  # noqa: S105 - the name of a rule, not a secret
    DEVELOPMENT = "development"  # the route does not exist in production


@dataclass(frozen=True)
class Limit:
    """At most this many requests in any window of this length."""

    requests: int
    window_s: int


@dataclass(frozen=True)
class RoutePolicy:
    """Routes with the same bucket share one count."""

    bucket: str
    access: Access
    limits: tuple[Limit, ...]  # shortest window first
    needs_counter: bool = False  # refuse when the shared counter cannot be read
    no_store: bool = False


class Limiter(Protocol):
    """The part of RateLimiter that is used here."""

    def is_allowed(
        self, key: str, limit: int, window_seconds: int, fail_closed: bool = False
    ) -> bool: ...


_MARKET = "/api/v1/market/"
ROUTES: dict[str, str] = {
    "/api/v1/health": "health",
    "/api/v1/jobs": "jobs",
    "/api/v1/career/analyse": "career",
    "/api/v1/career/cv-analyse": "cv",
    "/mcp": "mcp",
    "/metrics": "metrics",
    "/docs": "docs",
    "/docs/oauth2-redirect": "docs",
    "/openapi.json": "docs",
    f"{_MARKET}snapshot": "market",
    f"{_MARKET}snapshot-history": "market",
    f"{_MARKET}skills": "market",
    f"{_MARKET}roles": "market",
    f"{_MARKET}skill-cooccurrence": "market",
    f"{_MARKET}skill-matrix": "market",
    f"{_MARKET}skill-history": "market",
    f"{_MARKET}salary": "market",
    f"{_MARKET}salary-histogram": "market",
    f"{_MARKET}trending": "market",
    f"{_MARKET}hiring-velocity": "market",
    f"{_MARKET}cities": "market",
    f"{_MARKET}company-mix": "market",
    f"{_MARKET}sponsorship-by-sector": "market",
    f"{_MARKET}research": "market",
    f"{_MARKET}external/vacancy-trend": "market",
    f"{_MARKET}external/sponsor-verification": "market",
    f"{_MARKET}external/salary-benchmark": "market",
    f"{_MARKET}external/graduate-outcomes": "market",
    f"{_MARKET}entry-level/skill-shift": "market",
    f"{_MARKET}entry-level/universal-skills": "market",
    f"{_MARKET}entry-level/company-mix": "market",
}


def _policies() -> dict[str, RoutePolicy]:
    api = settings.api
    public, minute = Access.PUBLIC, _MINUTE
    career = (Limit(api.rate_career_per_minute, minute), Limit(api.rate_career_per_day, _DAY))
    policies = (
        RoutePolicy("health", public, (Limit(api.rate_health_per_minute, minute),)),
        RoutePolicy("market", public, (Limit(api.rate_market_per_minute, minute),)),
        # Claude sends the requests of many users from a few addresses.
        RoutePolicy("mcp", public, (Limit(api.rate_mcp_per_minute, minute),), no_store=True),
        RoutePolicy("jobs", public, (Limit(api.rate_jobs_per_minute, minute),)),
        RoutePolicy("career", public, career, needs_counter=True, no_store=True),
        RoutePolicy(
            "cv", public, (Limit(api.rate_cv_per_hour, _HOUR),), needs_counter=True, no_store=True
        ),
        RoutePolicy(
            "metrics", Access.TOKEN, (Limit(api.rate_metrics_per_minute, minute),), no_store=True
        ),
        RoutePolicy("docs", Access.DEVELOPMENT, (Limit(api.rate_other_per_minute, minute),)),
        # Addresses that are not a route: the answer is 404, and it is counted too.
        RoutePolicy("other", public, (Limit(api.rate_other_per_minute, minute),)),
    )
    return {policy.bucket: policy for policy in policies}


def policy_for(path: str) -> RoutePolicy:
    """The policy of a route, or the general one for any other address."""
    return _policies()[ROUTES.get(path, "other")]


def exceeded_limit(limiter: Limiter, policy: RoutePolicy, client: str) -> Limit | None:
    """Count one request. Returns the limit it goes over, or None when it may proceed."""
    for limit in policy.limits:
        allowed = limiter.is_allowed(
            f"{policy.bucket}:{limit.window_s}:{client}",
            limit=limit.requests,
            window_seconds=limit.window_s,
            fail_closed=policy.needs_counter,
        )
        if not allowed:
            return limit
    return None
