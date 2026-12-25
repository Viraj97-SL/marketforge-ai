"""
MarketForge AI — client addresses are kept only as keyed hashes.

Set IP_HASH_KEY to compare the security log across restarts and processes.
Without it each process uses its own random key, so its hashes cannot be matched
with those of another process, and the address itself is still never stored.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

from marketforge.config.settings import settings

PREFIX = "h:"
_PROCESS_KEY = secrets.token_bytes(32)


def _digest(key: bytes, purpose: str, address: str) -> str:
    message = f"{purpose}:{address}".encode()
    return PREFIX + hmac.new(key, message, hashlib.sha256).hexdigest()[:32]


def hash_ip(address: str | None) -> str:
    """The form in which an address may be stored or logged. Empty for no address."""
    if not address:
        return ""
    configured = settings.api.ip_hash_key.strip().encode()
    return _digest(configured or _PROCESS_KEY, "log", address)


def rate_limit_id(address: str) -> str:
    """
    The name an address is counted under in Redis.

    All API processes must get the same name, or each would keep its own count.
    So without IP_HASH_KEY the key comes from the secrets that they already share.
    """
    configured = settings.api.ip_hash_key.strip().encode()
    shared = "\n".join((settings.database_url, settings.redis_url, settings.llm.gemini_api_key))
    return _digest(configured or hashlib.sha256(shared.encode()).digest(), "rate", address)
