"""The commands and their exit codes (SPEC-007, FR-8 to FR-10)."""

from pathlib import Path

import pytest

from evals.cli import main
from evals.metrics import Metric
from evals.records import Scores, write


def _file(path: Path, hits: int, source: str = "offline") -> str:
    cases = {f"c{i}": (float(i < hits), 1.0) for i in range(100)}
    metric = Metric.build(cases, dict.fromkeys(cases, "dev"))
    fields = {"source": source, "created_at": "", "datasets": {}, "metrics": {"m": metric}}
    write(path, Scores.model_validate(fields))
    return str(path)


def test_compare_exit_codes(tmp_path: Path) -> None:
    good, bad = _file(tmp_path / "a.json", 90), _file(tmp_path / "b.json", 50)
    other = _file(tmp_path / "c.json", 90, "live")
    assert main(["compare", good, good]) == 0
    assert main(["compare", good, bad]) == 1
    assert main(["compare", bad, good]) == 0
    assert main(["compare", good, other]) == 2


def test_run_needs_a_key(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr("marketforge.config.settings.settings.llm.gemini_api_key", "")
    out = tmp_path / "run.json"
    assert main(["run", "--out", str(out)]) == 2
    assert "GEMINI_API_KEY" in capsys.readouterr().err
    assert not out.exists()


def test_a_dry_run_sends_nothing(
    spacy_model: None, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    out = tmp_path / "run.json"
    assert main(["run", "--suite", "career", "--dry-run", "--out", str(out)]) == 0
    assert "calls planned" in capsys.readouterr().out
    assert not out.exists()


def test_the_real_client_accepts_the_judge_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    """Builds the client without calling it, so a renamed option fails here."""
    from evals.judge import response_schema
    from marketforge.llm import make_llm

    monkeypatch.setattr("marketforge.config.settings.settings.llm.gemini_api_key", "not-real")
    client = make_llm(
        "deep",
        agent_name="eval_judge",
        department="evals",
        max_output_tokens=10,
        max_retries=1,
        thinking_level="low",
        response_mime_type="application/json",
        response_schema=response_schema(),
    )
    assert client.response_schema == response_schema()  # type: ignore[attr-defined]
