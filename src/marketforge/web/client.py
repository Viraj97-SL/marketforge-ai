"""
MarketForge AI — the address a request is counted under.

The API runs behind Railway's proxy, so the connection itself always comes from
the proxy. The address is the last entry of X-Forwarded-For, which is the one
added by the nearest proxy. Without that header (local development) it is the
address of the connection.

This holds only while exactly one proxy that appends to the header stands in
front of the API. Check it again before adding another one, such as a CDN: the
last entry would then be the CDN, and all visitors would share one count.
"""

from __future__ import annotations

from starlette.requests import Request

UNKNOWN = "unknown"


def client_address(request: Request) -> str:
    """The caller's address. Hash it before storing or logging it (utils.ip_hash)."""
    forwarded = request.headers.get("X-Forwarded-For")
    if forwarded:
        parts = [part.strip() for part in forwarded.split(",") if part.strip()]
        return parts[-1] if parts else UNKNOWN
    return request.client.host if request.client else UNKNOWN
