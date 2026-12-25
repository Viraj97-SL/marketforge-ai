"""Check the live API, the website and the age of the data from outside Railway (SPEC-006, FR-10).

python scripts/ci/watchdog.py state.json

Alerts through Telegram on the first failure and then once a day. The state file remembers what
was sent. Exits with 1 only if an alert could not be delivered: GitHub emails the owner about a
failed workflow, and a delivered alert needs no email. Standard library only.
"""

from __future__ import annotations

import http.client
import json
import os
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

API = "https://marketforge-backend.up.railway.app/api/v1"
SITE = "https://www.marketforge.digital/market"

# Tuesday and Thursday 07:00 UTC. A test compares this with marketforge.monitoring.schedule.
INGEST_WEEKDAYS = (1, 3)
INGEST_HOUR = 7
GRACE = timedelta(hours=3)
REPEAT_AFTER = timedelta(hours=23, minutes=30)  # a day, less the delay of an hourly schedule

ATTEMPTS = 3
RETRY_DELAY_S = 20
TIMEOUT_S = 30
MAX_BYTES = 5_000_000
MAX_WAIT_S = 60
HEADERS = {"User-Agent": "MarketForgeWatchdog/1.0"}

# http.client raises its own errors for a reply that breaks off.
NETWORK_ERRORS = (OSError, ValueError, http.client.HTTPException)

Problems = dict[str, str]
Fetch = Callable[[str], bytes]


def fetch(url: str) -> bytes:
    """Return the body of a 200 reply. Tries three times, so one lost packet is no alert."""
    for attempt in range(1, ATTEMPTS + 1):
        try:
            request = urllib.request.Request(url, headers=HEADERS)
            with urllib.request.urlopen(request, timeout=TIMEOUT_S) as reply:
                body: bytes = reply.read(MAX_BYTES)
                return body
        except NETWORK_ERRORS:
            if attempt == ATTEMPTS:
                raise
            time.sleep(RETRY_DELAY_S)
    raise AssertionError("unreachable")


def reason(exc: Exception) -> str:
    """Say what happened without quoting the reply or an address."""
    if isinstance(exc, urllib.error.HTTPError):
        return f"HTTP {exc.code}"
    cause = getattr(exc, "reason", None)
    return type(cause if isinstance(cause, Exception) else exc).__name__


def last_ingest_due(now: datetime) -> datetime:
    """When the latest ingest should have started, leaving out one still within its grace."""
    latest = now - GRACE
    slot = latest.replace(hour=INGEST_HOUR, minute=0, second=0, microsecond=0)
    while slot > latest or slot.weekday() not in INGEST_WEEKDAYS:
        slot -= timedelta(days=1)
    return slot


def is_older(value: object, due: datetime) -> bool | None:
    """None if the value is not a time."""
    try:
        moment = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return (moment.replace(tzinfo=UTC) if moment.tzinfo is None else moment) < due


def check_health(data: dict[str, Any], due: datetime) -> Problems:
    if data["status"] == "degraded":
        return {"database": "The API answers but cannot read its database. Check PostgreSQL."}
    old = is_older(data["last_ingestion"], due)
    if old is None:
        return {"ingestion": "The API does not know when jobs were last collected."}
    if old:
        text = f"No jobs were collected since the run due on {due:%a %d %b %H:%M} UTC."
        return {"ingestion": f"{text} Check the worker's cron and logs in Railway."}
    return {}


def check_snapshot(data: dict[str, Any], due: datetime) -> Problems:
    if not int(data["job_count"]):
        return {"snapshot": "The market snapshot has no jobs. Check the last ingest run."}
    if is_older(data["computed_at"], due) is not False:
        text = f"The market snapshot was not updated by the run due on {due:%a %d %b %H:%M} UTC."
        return {"snapshot": f"{text} That run failed or did not start. Check the worker's logs."}
    return {}


def check_jobs(data: dict[str, Any], _due: datetime) -> Problems:
    if data["jobs"] and int(data["total"]):
        return {}
    return {"jobs": "The job list is empty. Check the jobs table and the last ingest run."}


ENDPOINTS: dict[str, tuple[str, Callable[[dict[str, Any], datetime], Problems]]] = {
    "health": ("/health", check_health),
    "snapshot": ("/market/snapshot", check_snapshot),
    "jobs": ("/jobs?page=1&page_size=1", check_jobs),
}


def find_problems(get: Fetch, now: datetime) -> Problems:
    """Key and message of everything that is wrong now."""
    problems: Problems = {}
    due = last_ingest_due(now)
    for name, (path, check) in ENDPOINTS.items():
        try:
            problems |= check(json.loads(get(API + path)), due)
        except (*NETWORK_ERRORS, KeyError, TypeError) as exc:
            problems[f"{name}-down"] = (
                f"The API does not answer /{name} properly ({reason(exc)}). "
                "Check the API service in Railway."
            )
    try:
        if not get(SITE).strip():
            problems["site-down"] = "The website's market page is empty. Check its hosting."
    except NETWORK_ERRORS as exc:
        problems["site-down"] = f"The website does not load ({reason(exc)}). Check its hosting."
    return problems


def compose(problems: Problems, state: dict[str, str], now: datetime) -> tuple[str, dict[str, str]]:
    """The message to send, which may be empty, and the state if it is delivered."""
    due = {
        key
        for key in problems
        if key not in state or now - datetime.fromisoformat(state[key]) >= REPEAT_AFTER
    }
    recovered = sorted(state.keys() - problems.keys())
    lines = [f"\N{LARGE RED CIRCLE} {problems[key]}" for key in problems if key in due]
    if recovered:
        lines.append(f"\N{WHITE HEAVY CHECK MARK} Recovered: {', '.join(recovered)}.")
    kept = {key: now.isoformat() if key in due else state[key] for key in problems}
    message = "\n\n".join(["MarketForge watchdog", *lines]) if lines else ""
    return message, kept


def _post(token: str, chat_id: str, text: str) -> None:
    body = {"chat_id": chat_id, "text": text[:4000], "link_preview_options": {"is_disabled": True}}
    request = urllib.request.Request(
        f"https://api.telegram.org/bot{token}/sendMessage",
        data=json.dumps(body).encode(),
        headers={**HEADERS, "Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=TIMEOUT_S) as reply:
        if json.loads(reply.read(MAX_BYTES))["ok"] is not True:
            raise ValueError("refused")


def _wait_before_retry(exc: Exception) -> float | None:
    """Seconds to wait, or None if a retry is useless or would come too early."""
    if not isinstance(exc, urllib.error.HTTPError) or exc.code >= 500:
        return RETRY_DELAY_S
    if exc.code != 429:
        return None
    try:
        wait = float(json.loads(exc.read(MAX_BYTES))["parameters"]["retry_after"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return wait if 0 <= wait <= MAX_WAIT_S else None


def send(text: str) -> bool:
    """Send through Telegram. The address holds the token, so only error types are printed."""
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        print("::error::Add the secrets TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID to send alerts.")
        return False
    for last_try in (False, True):
        try:
            _post(token, chat_id, text)
            return True
        except Exception as exc:  # any error text could hold the address
            print(f"::error::Telegram did not take the message: {reason(exc)}")
            wait = _wait_before_retry(exc)
            if last_try or wait is None:
                return False
            time.sleep(wait)
    return False


def load_state(path: Path) -> dict[str, str]:
    """What was sent before. A missing or damaged file means nothing, so we alert again."""
    try:
        saved = json.loads(path.read_text())
        return {str(k): datetime.fromisoformat(v).isoformat() for k, v in saved.items()}
    except (OSError, ValueError, TypeError, AttributeError):
        return {}


def main(argv: list[str], get: Fetch = fetch, now: datetime | None = None) -> int:
    moment = now or datetime.now(UTC)
    path = Path(argv[0])
    state = load_state(path)
    problems = find_problems(get, moment)
    for key, text in problems.items():
        print(f"::warning title={key}::{text}")
    message, new_state = compose(problems, state, moment)
    if not message and os.environ.get("WATCHDOG_REPORT_OK") == "true":
        # Started by hand, which is how the owner tests the secrets.
        standing = f"{len(problems)} known problems" if problems else "all is well"
        message = f"MarketForge watchdog: {standing}."
    if message and not send(message):
        return 1
    if new_state != state:
        path.write_text(json.dumps(new_state))
    print(f"{len(problems)} problems, {'message sent' if message else 'nothing new to send'}.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
