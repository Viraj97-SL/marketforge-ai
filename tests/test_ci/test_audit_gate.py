"""The audit fails unless every vulnerability has a valid exception (SPEC-002, FR-4)."""

from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from scripts.ci import audit_gate as ag

TODAY = date(2026, 12, 25)
VULN = ag.Vulnerability("pkg", "1.0", frozenset({"PYSEC-1", "CVE-1"}), ())


def waiver(
    id: str = "CVE-1", package: str = "pkg", reason: str = "No fix.", days: int = 30
) -> ag.Waiver:
    return ag.Waiver(id, package, reason, TODAY + timedelta(days=days))


def test_vulnerability_without_exception_fails() -> None:
    errors, _ = ag.evaluate([VULN], [], TODAY)
    assert errors == ["pkg 1.0: CVE-1, PYSEC-1 (no fixed version) has no exception"]


@pytest.mark.parametrize("days", [0, 90])
def test_exception_matches_any_alias_until_its_last_day(days: int) -> None:
    assert ag.evaluate([VULN], [waiver(days=days)], TODAY) == ([], [])


@pytest.mark.parametrize(
    ("bad", "message"),
    [
        (waiver(days=-1), "expired on 2026-12-24"),
        (waiver(days=91), "more than 90 days"),
        (waiver(reason=" "), "has no reason"),
    ],
)
def test_invalid_exception_fails(bad: ag.Waiver, message: str) -> None:
    [error], _ = ag.evaluate([VULN], [bad], TODAY)
    assert message in error


def test_exception_for_another_package_does_not_count() -> None:
    errors, warnings = ag.evaluate([VULN], [waiver(package="other")], TODAY)
    assert len(errors) == 1
    assert "no longer needed" in warnings[0]


def test_warns_when_a_fix_is_published() -> None:
    fixed = ag.Vulnerability("pkg", "1.0", frozenset({"CVE-1"}), ("1.1",))
    errors, warnings = ag.evaluate([fixed], [waiver()], TODAY)
    assert errors == []
    assert "fixed in 1.1" in warnings[0]


def test_parses_report_and_lists_skipped_packages() -> None:
    vuln = {"id": "PYSEC-1", "aliases": ["CVE-1"], "fix_versions": []}
    report = {
        "dependencies": [
            {"name": "pkg", "version": "1.0", "vulns": [vuln, vuln]},
            {"name": "ghost", "skip_reason": "not on PyPI"},
        ]
    }
    assert ag.parse_audit(report) == ([VULN], ["ghost: not on PyPI"])


def test_an_empty_audit_is_an_error(tmp_path: Path) -> None:
    report = tmp_path / "audit.json"
    report.write_text(json.dumps({"dependencies": []}))
    with pytest.raises(SystemExit):
        ag.main([str(report)])


def test_quoted_date_is_rejected() -> None:
    text = '[[exception]]\nid="CVE-1"\npackage="pkg"\nreason="x"\nexpires="2027-01-01"\n'
    with pytest.raises(TypeError, match="without quotes"):
        ag.parse_waivers(text)


def test_the_real_exceptions_file_is_readable() -> None:
    root = Path(__file__).parents[2]
    waivers = ag.parse_waivers((root / ag.EXCEPTIONS).read_text())
    assert len({(w.package, w.id) for w in waivers}) == len(waivers)
