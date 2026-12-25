"""
MarketForge AI — read a CV in a separate process.

The process is stopped after 15 seconds or 512 MB (settings.api). Whatever a file
does to it, the API keeps running and the next upload gets a new process. The
file goes through a pipe and is never written to disk.
"""

from __future__ import annotations

import json
import math
import os
import subprocess
import sys
import threading

import structlog

from marketforge.config.settings import settings
from marketforge.cv.parser import ParsedCV

logger = structlog.get_logger(__name__)

# One file at a time per API process, because each may use the full memory limit.
_slot = threading.BoundedSemaphore(1)

# The process gets no other variables, so it holds no keys or database address.
_PASSED_ON = ("PATH", "LD_LIBRARY_PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP")


def _command(file_type: str) -> list[str]:
    api = settings.api
    limits = (api.cv_max_pages, api.cv_parse_memory_mb, math.ceil(api.cv_parse_timeout_s))
    # -P: do not import from the current folder.
    return [
        sys.executable,
        "-P",
        "-m",
        "marketforge.cv.parse_worker",
        file_type,
        *map(str, limits),
    ]


def _environment() -> dict[str, str]:
    env = {name: os.environ[name] for name in _PASSED_ON if name in os.environ}
    env["PYTHONPATH"] = os.pathsep.join(os.path.abspath(path) for path in sys.path if path)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _failed(reason: str) -> ParsedCV:
    logger.warning("cv.sandbox.failed", reason=reason)
    return ParsedCV(raw_text="", error=reason)


def _run(data: bytes, file_type: str) -> ParsedCV:
    try:
        done = subprocess.run(
            _command(file_type),
            input=data,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env=_environment(),
            timeout=settings.api.cv_parse_timeout_s,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return _failed("timeout")
    if done.returncode != 0:
        return _failed("crashed")
    try:
        cv = ParsedCV(**json.loads(done.stdout))
    except (ValueError, TypeError):
        return _failed("no_result")
    return _failed(cv.error) if cv.error else cv


def parse_cv_isolated(data: bytes, file_type: str) -> ParsedCV:
    """
    Like parser.parse_cv, in a separate process with limits.

    Never raises for a bad file: `.error` says why there is no text. "busy" means
    that other uploads took up the whole waiting time. Blocks, so call it in a thread.
    """
    if not _slot.acquire(timeout=settings.api.cv_parse_timeout_s):
        return _failed("busy")
    try:
        return _run(data, file_type)
    finally:
        _slot.release()
