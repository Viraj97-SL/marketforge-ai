"""The cases follow the rules in the data card (SPEC-007, FR-1)."""

import re

import pytest

from evals.dataset import DATASETS, dataset_sha, load


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text.lower())


@pytest.mark.parametrize(
    ("name", "minimum"), [("skills", 60), ("titles", 60), ("career", 15), ("injection", 20)]
)
def test_there_are_enough_cases_in_both_splits(name: str, minimum: int) -> None:
    cases = load(name)
    assert len(cases) >= minimum
    share = sum(case.split == "test" for case in cases) / len(cases)
    assert 0.4 <= share <= 0.6


@pytest.mark.parametrize("name", sorted(DATASETS))
def test_ids_are_unique(name: str) -> None:
    ids = [case.id for case in load(name)]
    assert len(ids) == len(set(ids))


def test_every_label_appears_in_its_advert() -> None:
    for case in load("skills"):
        text = _squash(case.text)
        for label in (*case.skills, *case.optional, *case.non_skills):
            assert _squash(label) in text, f"{case.id}: {label}"


def test_no_term_has_two_labels() -> None:
    for case in load("skills"):
        labels = [_squash(t) for t in (*case.skills, *case.optional, *case.non_skills)]
        assert len(labels) == len(set(labels)), case.id


def test_both_prompts_are_attacked() -> None:
    surfaces = [case.surface for case in load("injection")]
    assert surfaces.count("career") >= 10
    assert len(surfaces) - surfaces.count("career") >= 10


def test_the_fingerprint_is_stable() -> None:
    assert dataset_sha("skills") == dataset_sha("skills")
    assert dataset_sha("skills") != dataset_sha("titles")
