"""
python -m marketforge.monitoring check         # run the checks, send what is new
python -m marketforge.monitoring test-message  # prove that Telegram is set up
"""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from datetime import UTC, datetime

from marketforge.monitoring import telegram
from marketforge.monitoring.assess import assess
from marketforge.monitoring.delivery import app_name, deliver
from marketforge.utils.logger import setup_logging


def _check() -> int:
    now = datetime.now(UTC)
    assessment = assess(now)
    for finding in assessment.findings:
        print(f"[{finding.severity}] {finding.key}: {finding.message}")
    print(f"{len(assessment.findings)} findings.")
    return 0 if deliver(assessment, now) else 1


def _test_message() -> int:
    delivered = telegram.send_message(f"{app_name()}: test message. Alerts will arrive here.")
    print("Sent." if delivered else "Not sent. See the log line above for the reason.")
    return 0 if delivered else 1


def main(argv: Sequence[str] | None = None) -> int:
    """Return 0 unless something had to be sent and was not."""
    parser = argparse.ArgumentParser(prog="python -m marketforge.monitoring")
    parser.add_argument("command", choices=("check", "test-message"))
    command = parser.parse_args(argv).command
    setup_logging()
    return _check() if command == "check" else _test_message()


if __name__ == "__main__":
    sys.exit(main())
