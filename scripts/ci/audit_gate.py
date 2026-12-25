"""Fail on known vulnerabilities that have no valid exception (SPEC-002, FR-4).

pip-audit -r requirements.txt --no-deps --disable-pip -f json -o audit.json
python scripts/ci/audit_gate.py audit.json

Exceptions live in audit_exceptions.toml. Each needs an id, package, reason and expiry date.
"""

from __future__ import annotations

import json
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

EXCEPTIONS = Path("scripts/ci/audit_exceptions.toml")
MAX_AGE = timedelta(days=90)


@dataclass(frozen=True)
class Vulnerability:
    package: str
    version: str
    ids: frozenset[str]
    fixed_in: tuple[str, ...]

    def __str__(self) -> str:
        fix = f"fixed in {', '.join(self.fixed_in)}" if self.fixed_in else "no fixed version"
        return f"{self.package} {self.version}: {', '.join(sorted(self.ids))} ({fix})"


@dataclass(frozen=True)
class Waiver:
    """One entry in the exceptions file."""

    id: str
    package: str
    reason: str
    expires: date

    def problem(self, today: date) -> str | None:
        if not self.reason.strip():
            return "has no reason"
        if self.expires < today:
            return f"expired on {self.expires}"
        if self.expires > today + MAX_AGE:
            return f"expires on {self.expires}, more than {MAX_AGE.days} days from now"
        return None


def parse_audit(report: dict[str, Any]) -> tuple[list[Vulnerability], list[str]]:
    """Return the vulnerabilities, and the packages that could not be audited."""
    found: dict[tuple[str, str], Vulnerability] = {}
    skipped: list[str] = []
    for package in report["dependencies"]:
        if "skip_reason" in package:
            skipped.append(f"{package['name']}: {package['skip_reason']}")
        for vuln in package.get("vulns", []):
            # The advisory database can list the same ID more than once.
            found[package["name"], vuln["id"]] = Vulnerability(
                package=package["name"],
                version=package["version"],
                ids=frozenset([vuln["id"], *vuln["aliases"]]),
                fixed_in=tuple(vuln["fix_versions"]),
            )
    return list(found.values()), skipped


def parse_waivers(text: str) -> list[Waiver]:
    waivers = [Waiver(**entry) for entry in tomllib.loads(text).get("exception", [])]
    for waiver in waivers:
        if type(waiver.expires) is not date:
            raise TypeError(f"{waiver.id}: write expires as a date without quotes")
    return waivers


def evaluate(
    vulnerabilities: list[Vulnerability], waivers: list[Waiver], today: date
) -> tuple[list[str], list[str]]:
    """Return the errors, which fail CI, and the warnings, which do not."""
    errors: list[str] = []
    warnings: list[str] = []
    for waiver in waivers:
        if problem := waiver.problem(today):
            errors.append(f"exception {waiver.id} for {waiver.package} {problem}")

    used: set[Waiver] = set()
    for vuln in vulnerabilities:
        matches = {w for w in waivers if w.package == vuln.package and w.id in vuln.ids}
        used |= matches
        if not matches:
            errors.append(f"{vuln} has no exception")
        elif vuln.fixed_in:
            warnings.append(f"{vuln}: upgrade and remove the exception")
    warnings += [
        f"exception {w.id} for {w.package} is no longer needed, remove it"
        for w in waivers
        if w not in used
    ]
    return errors, warnings


def main(argv: list[str]) -> int:
    report = json.loads(Path(argv[0]).read_text())
    if not report["dependencies"]:
        sys.exit("The audit covered no packages, so it proves nothing.")
    vulnerabilities, skipped = parse_audit(report)
    waivers = parse_waivers(EXCEPTIONS.read_text())
    errors, warnings = evaluate(vulnerabilities, waivers, datetime.now(UTC).date())
    errors += [f"not audited: {item}" for item in skipped]

    for warning in warnings:
        print(f"::warning file={EXCEPTIONS}::{warning}")
    for error in errors:
        print(f"::error file={EXCEPTIONS}::{error}")
    print(
        f"{len(report['dependencies'])} packages, {len(vulnerabilities)} known vulnerabilities, "
        f"{len(waivers)} exceptions, {len(errors)} errors."
    )
    return int(bool(errors))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
