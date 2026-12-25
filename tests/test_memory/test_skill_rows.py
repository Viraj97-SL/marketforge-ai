"""No published figure counts a skill that was guessed from the job's role."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from sqlalchemy import Engine, text

from marketforge.memory.skill_rows import found_skills

ROOT = Path(__file__).parents[2]
# These read the raw table on purpose: they write it, define it, or filter by method.
MAY_NAME_THE_TABLE = {
    "memory/backfill.py",
    "memory/postgres.py",
    "memory/skill_rows.py",
    "agents/ml_engineering/lead_agent.py",
    "agents/ops_monitor/lead_agent.py",
    "monitoring/readings.py",
}
TABLE_IN_CODE = re.compile(r"""["'](?:market\.)?job_skills["']|(?:FROM|JOIN)\s+\S*job_skills""")


def test_guessed_skills_are_left_out(db: tuple[Engine, str]) -> None:
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(
            text(
                f"INSERT INTO {prefix}jobs (job_id, title, company, location, source,"
                " dedup_hash, run_id)"
                " VALUES ('j', 'Data Scientist', 'A', 'London', 'adzuna', 'h', 'r')"
            )
        )
        for skill, method in (("NumPy", "role_inference"), ("SQL", "gate1")):
            conn.execute(
                text(
                    f"INSERT INTO {prefix}job_skills (job_id, skill, extraction_method)"
                    " VALUES ('j', :skill, :method)"
                ),
                {"skill": skill, "method": method},
            )
        rows = conn.execute(text(f"SELECT skill FROM {found_skills(not prefix)} s")).scalars()
        assert list(rows) == ["SQL"]


@pytest.mark.parametrize("folder", ["src/marketforge", "api"])
def test_readers_do_not_use_the_raw_table(folder: str) -> None:
    root = ROOT / folder
    direct = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*.py")
        if TABLE_IN_CODE.search(path.read_text(encoding="utf-8"))
    }
    assert direct <= MAY_NAME_THE_TABLE


def test_the_worker_stores_no_guesses() -> None:
    assert "role_inference" not in (ROOT / "worker.py").read_text(encoding="utf-8")
