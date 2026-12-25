"""Files the tools write: raw replies of a run, and the scores made from them."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import BaseModel, ConfigDict

from evals.metrics import Metric

Suite = Literal["skills", "career", "injection", "judge"]
MAIN = "main"


class Call(BaseModel):
    """One model call with everything needed to score it again later."""

    model_config = ConfigDict(extra="forbid", protected_namespaces=())

    suite: Suite
    case_id: str
    variant: str = MAIN
    model: str
    prompt: str
    # The text the judge was asked about. It can be a damaged copy of a career reply.
    subject: str | None = None
    reply: str | None = None
    error: str | None = None
    latency_s: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


class Run(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["run"] = "run"
    started_at: str
    split: str
    suites: list[Suite]
    models: dict[str, str]
    datasets: dict[str, str]
    max_usd: float
    spent_usd: float = 0.0
    planned_calls: int = 0
    calls: list[Call] = []

    @property
    def unanswered(self) -> int:
        return self.planned_calls - sum(call.reply is not None for call in self.calls)


class Scores(BaseModel):
    model_config = ConfigDict(extra="forbid")

    kind: Literal["scores"] = "scores"
    source: Literal["offline", "live"]
    created_at: str
    split: str = "all"
    models: dict[str, str] = {}
    versions: dict[str, str] = {}
    datasets: dict[str, str]
    unanswered: int = 0
    metrics: dict[str, Metric]
    # Tables and lists for the report. Nothing here is compared.
    details: dict[str, Any] = {}


Record = TypeVar("Record", bound=BaseModel)


def read(path: Path, kind: type[Record]) -> Record:
    return kind.model_validate_json(path.read_text(encoding="utf-8"))


def write(path: Path, record: BaseModel) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(record.model_dump_json(indent=1) + "\n", encoding="utf-8")
