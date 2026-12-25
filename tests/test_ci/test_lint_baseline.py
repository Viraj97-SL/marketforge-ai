"""The lint baseline lets known findings through, and nothing else (SPEC-002, FR-1)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts.ci import lint_baseline as lb

UNUSED = lb.Finding("src/a.py", 3, "F401", "`os` imported but unused")
UNUSED_TOO = lb.Finding("src/a.py", 9, "F401", "`re` imported but unused")


def test_known_findings_pass_even_when_their_line_moves() -> None:
    assert lb.check([UNUSED_TOO], {"src/a.py": {"F401": 1}}, None) == 0


def test_new_finding_fails_and_names_file_line_and_rule(capsys: pytest.CaptureFixture[str]) -> None:
    assert lb.check([UNUSED, UNUSED_TOO], {"src/a.py": {"F401": 1}}, None) == 1
    assert "src/a.py:9: F401 `re` imported but unused" in capsys.readouterr().out


def test_a_fix_elsewhere_does_not_pay_for_a_new_finding() -> None:
    assert lb.check([UNUSED], {"src/b.py": {"F401": 5}, "src/a.py": {"E501": 5}}, None) == 1


def test_fewer_findings_pass_and_ask_for_an_update(capsys: pytest.CaptureFixture[str]) -> None:
    assert lb.check([UNUSED], {"src/a.py": {"F401": 2}}, None) == 0
    assert "lint_baseline.py update" in capsys.readouterr().out


def test_baseline_may_not_grow_compared_with_the_base_commit() -> None:
    findings, baseline = [UNUSED, UNUSED_TOO], {"src/a.py": {"F401": 2}}
    assert lb.check(findings, baseline, base={"src/a.py": {"F401": 1}}) == 1
    assert lb.check(findings, baseline, base={}) == 1
    assert lb.check(findings, baseline, base=baseline) == 0


def test_update_records_a_fall_and_refuses_a_rise(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    target = tmp_path / "baseline.json"
    monkeypatch.setattr(lb, "BASELINE", target)
    assert lb.update([UNUSED], {"src/a.py": {"F401": 2}}) == 0
    assert json.loads(target.read_text()) == {"src/a.py": {"F401": 1}}
    assert lb.update([UNUSED, UNUSED_TOO], {"src/a.py": {"F401": 1}}) == 1
    assert json.loads(target.read_text()) == {"src/a.py": {"F401": 1}}


def test_parses_ruff_output(tmp_path: Path) -> None:
    item = {
        "filename": str(tmp_path / "src/a.py"),
        "location": {"row": 3, "column": 1},
        "code": None,
        "message": "Expected an expression",
    }
    [finding] = lb.parse_ruff(json.dumps([item]), tmp_path)
    assert str(finding) == "src/a.py:3: syntax-error Expected an expression"


def test_ruff_reports_a_real_unused_import(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    (tmp_path / "bad.py").write_text("import os\n\nx = {  }\n")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(lb, "TARGETS", ("bad.py",))
    assert lb.count(lb.collect()) == {"bad.py": {"F401": 1, "unformatted": 1}}


def test_unknown_base_commit_is_an_error_not_a_pass() -> None:
    with pytest.raises(SystemExit):
        lb.baseline_at("no-such-ref")
