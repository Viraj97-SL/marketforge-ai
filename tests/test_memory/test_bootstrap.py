"""SPEC-005: a failed bootstrap ends with an error, and seeding works on both databases."""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import Engine, text

from marketforge.nlp.taxonomy import SKILL_TAXONOMY
from scripts import bootstrap

Db = tuple[Engine, str]


def test_taxonomy_is_seeded_once(db: Db) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(text(f"DELETE FROM {prefix}skill_taxonomy"))
    for _ in range(2):
        assert bootstrap.seed_taxonomy() == len(SKILL_TAXONOMY)
    with engine.connect() as conn:
        rows = conn.execute(text(f"SELECT COUNT(*) FROM {prefix}skill_taxonomy")).scalar()
    assert rows == len({entry["canonical"] for entry in SKILL_TAXONOMY})


@pytest.mark.parametrize(
    ("database", "seeded", "others", "code"),
    [(True, 1, True, 0), (True, 1, False, 0), (True, 0, True, 1), (False, 1, True, 1)],
)
def test_exit_code(
    monkeypatch: pytest.MonkeyPatch, database: bool, seeded: int, others: bool, code: int
) -> None:
    results: dict[str, Any] = {
        "init_db": database,
        "seed_taxonomy": seeded,
        "check_redis": others,
        "check_llm": others,
    }
    for name, result in results.items():
        monkeypatch.setattr(bootstrap, name, lambda result=result: result)
    assert bootstrap.main() == code
