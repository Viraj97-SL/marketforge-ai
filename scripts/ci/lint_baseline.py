"""Fail on ruff findings that are not in the recorded baseline (SPEC-002, FR-1).

python scripts/ci/lint_baseline.py check                 # compare the code with the baseline
python scripts/ci/lint_baseline.py check --base HEAD^1   # also refuse a baseline that grew
python scripts/ci/lint_baseline.py update                # record a lower count

Findings are counted per file and rule, because line numbers move with every edit.
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

BASELINE = Path("scripts/ci/lint_baseline.json")
TARGETS = ("src", "tests", "scripts/ci", "evals")

Counts = dict[str, dict[str, int]]


@dataclass(frozen=True, order=True)
class Finding:
    file: str
    line: int
    rule: str
    message: str = field(compare=False)

    def __str__(self) -> str:
        return f"{self.file}:{self.line}: {self.rule} {self.message}"


def _run(*command: str, allowed: tuple[int, ...] = (0,)) -> str:
    done = subprocess.run(command, capture_output=True, text=True, check=False)
    if done.returncode not in allowed:
        sys.exit(f"{' '.join(command)} exited with {done.returncode}:\n{done.stderr}")
    return done.stdout


def parse_ruff(output: str, root: Path) -> list[Finding]:
    """Read the JSON output of `ruff check` or `ruff format --check`.

    A file that is not formatted is one finding of the rule `unformatted`.
    """
    items: list[dict[str, Any]] = json.loads(output)
    return [
        Finding(
            file=Path(item["filename"]).relative_to(root).as_posix(),
            line=item["location"]["row"],
            rule=item["code"] or "syntax-error",
            message=item["message"],
        )
        for item in items
    ]


def collect() -> list[Finding]:
    options = ("--output-format", "json", *TARGETS)
    lint = _run("ruff", "check", *options, allowed=(0, 1))
    formatting = _run("ruff", "format", "--check", *options, allowed=(0, 1))
    root = Path.cwd()
    return sorted(parse_ruff(lint, root) + parse_ruff(formatting, root))


def count(findings: list[Finding]) -> Counts:
    counts: Counts = {}
    for (file, rule), number in sorted(Counter((f.file, f.rule) for f in findings).items()):
        counts.setdefault(file, {})[rule] = number
    return counts


def increases(old: Counts, new: Counts) -> list[tuple[str, str, int, int]]:
    """Every (file, rule, old, new) where the new count is higher."""
    return [
        (file, rule, old.get(file, {}).get(rule, 0), number)
        for file, rules in new.items()
        for rule, number in rules.items()
        if number > old.get(file, {}).get(rule, 0)
    ]


def baseline_at(ref: str) -> Counts | None:
    """The baseline in another commit, or None if that commit has none."""
    commit = _run("git", "rev-parse", "--verify", f"{ref}^{{commit}}").strip()
    if not _run("git", "ls-tree", commit, "--", BASELINE.as_posix()):
        return None
    counts: Counts = json.loads(_run("git", "show", f"{commit}:{BASELINE.as_posix()}"))
    return counts


def check(findings: list[Finding], baseline: Counts, base: Counts | None) -> int:
    current = count(findings)
    failed = False

    for file, rule, allowed, found in increases(baseline, current):
        failed = True
        print(f"\n{file}: {found} x {rule}, the baseline allows {allowed}. One of these is new:")
        for finding in findings:
            if (finding.file, finding.rule) == (file, rule):
                print(f"  {finding}")
                print(f"::error file={file},line={finding.line},title=ruff {rule}::{finding}")

    for file, rule, before, after in increases(base, baseline) if base is not None else []:
        failed = True
        print(f"::error file={BASELINE}::{file} {rule} rose from {before} to {after}.")
        print("The baseline may only shrink. Fix the finding instead of recording it.")

    if fell := increases(current, baseline):
        print(f"::warning file={BASELINE}::{len(fell)} counts fell. Update the baseline.")
        for file, rule, now, recorded in fell:
            print(f"  {file} {rule}: {recorded} recorded, {now} found")
        print("Run `python scripts/ci/lint_baseline.py update` and commit the result.")

    total = sum(sum(rules.values()) for rules in current.values())
    print(f"\n{total} known findings. " + ("New findings: FAILED." if failed else "None are new."))
    return int(failed)


def update(findings: list[Finding], baseline: Counts | None) -> int:
    current = count(findings)
    if baseline is not None and (grown := increases(baseline, current)):
        for file, rule, allowed, found in grown:
            print(f"{file} {rule}: {found} found, the baseline allows {allowed}")
        print("Not updated. The baseline may only shrink, so fix these first.")
        return 1
    BASELINE.write_text(json.dumps(current, indent=2, sort_keys=True) + "\n")
    print(f"Wrote {BASELINE}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compare ruff findings with the baseline.")
    parser.add_argument("command", choices=("check", "update"))
    parser.add_argument("--base", help="commit whose baseline this one must not exceed")
    args = parser.parse_args(argv)

    baseline: Counts | None = json.loads(BASELINE.read_text()) if BASELINE.exists() else None
    if args.command == "update":
        return update(collect(), baseline)
    if baseline is None:
        sys.exit(f"{BASELINE} is missing")
    return check(collect(), baseline, baseline_at(args.base) if args.base else None)


if __name__ == "__main__":
    sys.exit(main())
