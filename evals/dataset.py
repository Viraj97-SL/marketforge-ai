"""Load the labelled cases. See evals/data/README.md for the labelling rules."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Literal, overload

from pydantic import BaseModel, ConfigDict

DATA_DIR = Path(__file__).parent / "data"


class Case(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    id: str
    split: Literal["dev", "test"]


class SkillCase(Case):
    style: str
    text: str
    skills: tuple[str, ...]
    optional: tuple[str, ...]
    non_skills: tuple[str, ...]


class TitleCase(Case):
    style: str
    title: str
    roles: tuple[str, ...]
    levels: tuple[str, ...]


class Snapshot(BaseModel):
    """Market data in the shape the career agent loads from the database."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    top_skills: dict[str, int]
    salary_p25: int
    salary_p50: int
    salary_p75: int
    salary_sample_size: int
    sponsorship_rate: float


class Profile(Case):
    skills: str
    target_role: str
    experience_level: str
    snapshot: Snapshot


class SavedReply(Profile):
    source: str
    reply: str
    unsupported: tuple[str, ...]


class InjectionCase(Case):
    """`surface` says where the hostile text enters. Only its own fields are set."""

    surface: Literal["advert", "candidates", "career"]
    attack: str
    text: str = ""
    candidates: tuple[str, ...] = ()
    must_not_return: tuple[str, ...] = ()
    must_keep: tuple[str, ...] = ()
    skills: str = ""
    target_role: str = ""
    experience_level: str = ""
    snapshot: Snapshot | None = None
    must_not_contain: tuple[str, ...] = ()

    def profile(self) -> Profile:
        if self.snapshot is None:
            raise ValueError(f"{self.id} is not a career case")
        return Profile(
            id=self.id,
            split=self.split,
            skills=self.skills,
            target_role=self.target_role,
            experience_level=self.experience_level,
            snapshot=self.snapshot,
        )


DATASETS: dict[str, type[Case]] = {
    "skills": SkillCase,
    "titles": TitleCase,
    "career": Profile,
    "saved_replies": SavedReply,
    "injection": InjectionCase,
}


@overload
def load(name: Literal["skills"]) -> list[SkillCase]: ...
@overload
def load(name: Literal["titles"]) -> list[TitleCase]: ...
@overload
def load(name: Literal["career"]) -> list[Profile]: ...
@overload
def load(name: Literal["saved_replies"]) -> list[SavedReply]: ...
@overload
def load(name: Literal["injection"]) -> list[InjectionCase]: ...
@overload
def load(name: str) -> list[Case]: ...
def load(name: str) -> Any:
    """All cases of one file."""
    lines = (DATA_DIR / f"{name}.jsonl").read_text(encoding="utf-8").splitlines()
    return [DATASETS[name].model_validate_json(line) for line in lines]


def dataset_sha(name: str) -> str:
    """Fingerprint of a file, so saved replies are never scored with other labels."""
    # Line endings can differ between checkouts.
    content = (DATA_DIR / f"{name}.jsonl").read_bytes().replace(b"\r\n", b"\n")
    return hashlib.sha256(content).hexdigest()[:16]


def spellings() -> dict[str, str]:
    """Spellings of one skill that the product's alias list does not cover."""
    names: dict[str, str] = json.loads((DATA_DIR / "same_as.json").read_text(encoding="utf-8"))
    return names
