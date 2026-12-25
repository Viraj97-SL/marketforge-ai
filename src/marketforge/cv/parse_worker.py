"""
Read one CV in its own process. Started by marketforge.cv.sandbox.

The file arrives on stdin and the result leaves on stdout as JSON. Import only
what parsing needs: every import is paid for on each upload, in time and memory.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from dataclasses import asdict

import structlog

from marketforge.cv.parser import ParsedCV, parse_cv


def limit_resources(memory_mb: int, cpu_s: int) -> None:
    """Cap memory and processor time. Windows has no such limits, only the timeout."""
    if sys.platform == "win32":
        return
    import resource

    wanted = (
        (resource.RLIMIT_AS, memory_mb * 1024 * 1024),
        (resource.RLIMIT_CPU, cpu_s),
        (resource.RLIMIT_CORE, 0),  # a crash dump would write the CV to disk
    )
    for kind, value in wanted:
        try:
            resource.setrlimit(kind, (value, value))
        except (ValueError, OSError):  # macOS refuses a memory limit
            continue


def silence_logs() -> None:
    """Library warnings can quote the file, and stdout carries the result."""
    logging.disable(logging.CRITICAL)
    structlog.configure(logger_factory=structlog.ReturnLoggerFactory())


def parse_to_json(data: bytes, file_type: str, max_pages: int) -> bytes:
    try:
        cv = parse_cv(data, file_type, max_pages=max_pages)
    except MemoryError:
        cv = ParsedCV(raw_text="", error="out_of_memory")
    return json.dumps(asdict(cv)).encode()


def main(argv: list[str]) -> None:
    file_type, max_pages, memory_mb, cpu_s = argv[0], *map(int, argv[1:4])
    limit_resources(memory_mb, cpu_s)
    silence_logs()
    result_pipe = sys.stdout.buffer
    with open(os.devnull, "w") as nowhere:
        sys.stdout = nowhere  # nothing printed by a library may mix with the result
        result = parse_to_json(sys.stdin.buffer.read(), file_type, max_pages)
        sys.stdout = sys.__stdout__
    result_pipe.write(result)
    result_pipe.flush()


if __name__ == "__main__":
    main(sys.argv[1:])
