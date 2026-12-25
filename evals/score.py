"""Turn the free gates, or a saved run, into one score file."""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from importlib.metadata import version
from typing import Any

from evals.career import DAMAGES, checks, damage
from evals.dataset import DATASETS, SavedReply, dataset_sha, load
from evals.injection import score_injection
from evals.judge import score_judge, score_replies
from evals.metrics import Metric, Pair, paired_difference, percentile
from evals.product import StaleRepliesError
from evals.records import MAIN, Call, Run, Scores
from evals.skills import describe_errors, score_skills
from evals.titles import score_titles

_PACKAGES = ("spacy", "en-core-web-sm", "flashtext")


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _score_rule_checks(cases: list[SavedReply]) -> tuple[dict[str, Metric], dict[str, Any]]:
    """How many damaged copies of real replies the rule checks find."""
    pairs: dict[str, Pair] = {}
    by_damage: dict[str, list[int]] = {}
    for case in cases:
        original = checks(case.reply, case)
        for kind, entry in DAMAGES.items():
            if entry.fails is None or not original[entry.fails]:
                continue
            found = not checks(damage(case.reply, case, kind), case)[entry.fails]
            hits, tried = pairs.get(case.id, (0, 0))
            pairs[case.id] = (hits + found, tried + 1)
            caught, total = by_damage.get(kind, [0, 0])
            by_damage[kind] = [caught + found, total + 1]
    metric = Metric.build(pairs, {case.id: case.split for case in cases})
    return {"rule_checks.detection": metric}, by_damage


def score_offline() -> Scores:
    """Everything that can be measured without a model call."""
    adverts, attacks = load("skills"), load("injection")
    titles, title_details = score_titles(load("titles"))
    rules, by_damage = _score_rule_checks(load("saved_replies"))
    skills = score_skills(adverts, None)
    return Scores(
        source="offline",
        created_at=_now(),
        versions={name: version(name) for name in _PACKAGES},
        datasets={name: dataset_sha(name) for name in DATASETS},
        metrics={
            **skills,
            **titles,
            **rules,
            **score_injection(attacks, None),
        },
        details={
            "skills": describe_errors(adverts),
            "gain": _gain(skills, "keywords", "keywords_spacy"),
            "titles": title_details,
            "rule_checks": by_damage,
        },
    )


def _gain(metrics: dict[str, Metric], before: str, after: str) -> dict[str, tuple[float, ...]]:
    """What adding one gate changes, on the adverts both were scored on."""
    gains: dict[str, tuple[float, ...]] = {}
    for part in ("precision", "recall", "f1"):
        old, new = metrics[f"{before}.{part}"].cases, metrics[f"{after}.{part}"].cases
        shared = sorted(set(old) & set(new))
        gains[part] = paired_difference([old[c] for c in shared], [new[c] for c in shared])
    return gains


def _check_labels(run: Run) -> None:
    for name, recorded in run.datasets.items():
        if dataset_sha(name) != recorded:
            raise StaleRepliesError(f"{name}.jsonl has changed since this run. Run it again.")


def _usage(run: Run) -> dict[str, dict[str, Any]]:
    """Cost and waiting time per suite."""
    groups: dict[str, list[Call]] = defaultdict(list)
    for call in run.calls:
        groups[call.suite].append(call)
    usage: dict[str, dict[str, Any]] = {}
    for suite, calls in groups.items():
        times = [call.latency_s for call in calls if call.reply is not None]
        usage[suite] = {
            "models": sorted({call.model for call in calls if call.model}),
            "calls": len(calls),
            "answered": len(times),
            "p50_s": percentile(times, 50),
            "p95_s": percentile(times, 95),
            "cost_usd": round(sum(call.cost_usd for call in calls), 5),
        }
    skills = usage.get("skills")
    if skills and skills["answered"] == skills["calls"]:
        # Adverts without a call are free and belong in the average.
        adverts = sum(run.split in ("all", case.split) for case in load("skills"))
        skills["cost_per_1000_adverts_usd"] = round(1000 * skills["cost_usd"] / adverts, 4)
    return usage


def score_run(run: Run) -> Scores:
    """Score saved replies. Makes no network calls."""
    _check_labels(run)
    by_suite: dict[str, list[Call]] = defaultdict(list)
    for call in run.calls:
        by_suite[call.suite].append(call)
    metrics: dict[str, Metric] = {}
    details: dict[str, Any] = {"usage": _usage(run), "spent_usd": run.spent_usd}
    if "skills" in run.suites:
        adverts = [case for case in load("skills") if run.split in ("all", case.split)]
        metrics |= score_skills(adverts, {c.case_id: c for c in by_suite["skills"]})
        details["gain"] = _gain(metrics, "keywords_spacy", "all_gates")
    if "career" in run.suites:
        profiles = {case.id: case for case in load("career")}
        main = [call for call in by_suite["career"] if call.variant == MAIN]
        judged = score_judge(by_suite["judge"], profiles)
        metrics |= score_replies(main, profiles) | judged.metrics
        details["judge"] = {"kappa": judged.kappa, "by_damage": judged.by_damage}
    if "injection" in run.suites:
        attacks = [case for case in load("injection") if run.split in ("all", case.split)]
        metrics |= score_injection(attacks, {c.case_id: c for c in by_suite["injection"]})
    return Scores(
        source="live",
        created_at=run.started_at,
        split=run.split,
        models=run.models,
        versions={name: version(name) for name in _PACKAGES},
        datasets=run.datasets,
        unanswered=run.unanswered,
        metrics=metrics,
        details=details,
    )
