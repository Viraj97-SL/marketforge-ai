"""Commands: run, score, offline, compare, tools, report. See evals/README.md."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import get_args

from evals import tool_use
from evals.compare import DEFAULT_THRESHOLD, UnusableScoresError, compare, describe
from evals.live import DEFAULT_MAX_USD, make_plan, run
from evals.product import StaleRepliesError
from evals.records import Run, Scores, Suite, read, write
from evals.report import render, summary
from evals.score import score_offline, score_run
from marketforge.config.settings import settings

RESULTS = Path("evals/results")
_RUNNABLE = [suite for suite in get_args(Suite) if suite != "judge"]


def _run(args: argparse.Namespace) -> int:
    suites = _RUNNABLE if "all" in args.suite else list(dict.fromkeys(args.suite))
    if args.dry_run:
        total = make_plan(suites, args.split, args.judge).total
        print(f"{total} calls planned, cap ${args.max_usd:.2f}. Nothing was sent.")
        return 0
    if not settings.llm.gemini_api_key:
        print("Set GEMINI_API_KEY in the environment or .env first.", file=sys.stderr)
        return 2
    result = run(
        suites=suites,
        split=args.split,
        judge=args.judge,
        max_usd=args.max_usd,
        concurrency=args.concurrency,
    )
    write(args.out, result)
    print(f"Wrote {args.out}: {result.planned_calls} calls, ${result.spent_usd:.4f} counted.")
    if result.unanswered:
        reasons = sorted({call.error for call in result.calls if call.error})
        print(f"Incomplete: {result.unanswered} without a reply ({', '.join(reasons)}).")
    return 1 if result.unanswered else 0


def _write_scores(scores: Scores, args: argparse.Namespace) -> int:
    write(args.out, scores)
    table = summary(scores)
    print(table)
    if args.summary:
        with args.summary.open("a", encoding="utf-8") as file:
            file.write(f"## Evaluation\n\n{table}")
    print(f"Wrote {args.out}")
    return 0


def _score(args: argparse.Namespace) -> int:
    try:
        return _write_scores(score_run(read(args.replies, Run)), args)
    except StaleRepliesError as error:
        print(f"Cannot score: {error}", file=sys.stderr)
        return 2


def _offline(args: argparse.Namespace) -> int:
    return _write_scores(score_offline(), args)


def _compare(args: argparse.Namespace) -> int:
    try:
        rows = compare(read(args.baseline, Scores), read(args.new, Scores), args.threshold)
    except UnusableScoresError as error:
        print(f"Cannot compare: {error}", file=sys.stderr)
        return 2
    for row in rows:
        print(describe(row))
    failed = any(row.status == "regression" for row in rows)
    print("\nRegression found." if failed else "\nNo regression.")
    return int(failed)


def _report(args: argparse.Namespace) -> int:
    live = read(args.live, Scores) if args.live.exists() else None
    args.out.write_text(render(read(args.offline, Scores), live), encoding="utf-8")
    print(f"Wrote {args.out}. Live results: {'included' if live else 'not run yet'}.")
    return 0


def _tools(args: argparse.Namespace) -> int:
    if not settings.llm.gemini_api_key:
        print("Set GEMINI_API_KEY in the environment or .env first.", file=sys.stderr)
        return 2
    done = asyncio.run(tool_use.run(args.max_usd))
    write(args.out, done)
    print(tool_use.summary(done))
    print(f"Wrote {args.out}: ${done.spent_usd:.4f} counted.")
    return int(any(not answer.text for answer in done.answers))


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m evals", description=__doc__)
    commands = parser.add_subparsers(required=True)

    live = commands.add_parser("run", help="ask the real models; costs money")
    live.add_argument("--suite", action="append", choices=["all", *_RUNNABLE])
    live.add_argument("--split", choices=["all", "dev", "test"], default="all")
    live.add_argument("--judge", action=argparse.BooleanOptionalAction, default=True)
    live.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD)
    live.add_argument("--concurrency", type=int, default=4)
    live.add_argument("--dry-run", action="store_true", help="count the calls and stop")
    live.add_argument("--out", type=Path, required=True)
    live.set_defaults(command=_run)

    score = commands.add_parser("score", help="score saved replies, offline")
    score.add_argument("replies", type=Path)
    score.add_argument("--out", type=Path, default=RESULTS / "live.json")
    score.add_argument("--summary", type=Path, help="also append the table to this file")
    score.set_defaults(command=_score)

    free = commands.add_parser("offline", help="score everything that needs no model call")
    free.add_argument("--out", type=Path, default=RESULTS / "offline.json")
    free.set_defaults(command=_offline, summary=None)

    change = commands.add_parser("compare", help="exit 1 on a regression, 2 if not comparable")
    change.add_argument("baseline", type=Path)
    change.add_argument("new", type=Path)
    change.add_argument("--threshold", type=float, default=DEFAULT_THRESHOLD)
    change.set_defaults(command=_compare)

    tools = commands.add_parser("tools", help="20 questions for the MCP tools; costs money")
    tools.add_argument("--max-usd", type=float, default=DEFAULT_MAX_USD)
    tools.add_argument("--out", type=Path, default=RESULTS / "tool-use.json")
    tools.set_defaults(command=_tools)

    report = commands.add_parser("report", help="write the report from score files")
    report.add_argument("--offline", type=Path, default=RESULTS / "offline.json")
    report.add_argument("--live", type=Path, default=RESULTS / "live.json")
    report.add_argument("--out", type=Path, default=Path("docs/evals/REPORT.md"))
    report.set_defaults(command=_report)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    if getattr(args, "suite", ()) is None:
        args.suite = ["all"]
    result: int = args.command(args)
    return result
