"""Who may read /metrics."""

from __future__ import annotations

import hmac

from marketforge.config.settings import settings


def may_read_metrics(authorization: str | None) -> bool:
    """True only when METRICS_TOKEN is set and sent as `Authorization: Bearer <token>`."""
    token = settings.api.metrics_token.strip()
    if not token or not authorization:
        return False
    return hmac.compare_digest(authorization.encode(), f"Bearer {token}".encode())
