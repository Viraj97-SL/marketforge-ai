"""Create the AI scraper's two tables (SPEC-003 section 8)."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.engine import Engine

# One row per careers page. `status`: new / active / failed, or paused by the owner.
# `recipe` is JSON, checked again each time it is read.
_RECIPES = """
CREATE TABLE IF NOT EXISTS {schema}scrape_recipes (
    page_url        TEXT PRIMARY KEY,
    company         TEXT NOT NULL,
    status          TEXT NOT NULL DEFAULT 'new',
    recipe          TEXT,
    learned_at      {moment},
    last_attempt_at {moment},
    last_visit_at   {moment},
    last_outcome    TEXT,
    reason          TEXT
)
"""
# Jobs that could not be shown to be on their page. Nothing reads them into a figure.
_QUARANTINE = """
CREATE TABLE IF NOT EXISTS {schema}quarantined_jobs (
    id            TEXT PRIMARY KEY,
    company       TEXT NOT NULL,
    page_url      TEXT NOT NULL,
    title         TEXT,
    location      TEXT,
    reason        TEXT NOT NULL,
    first_seen_at {moment} NOT NULL,
    last_seen_at  {moment} NOT NULL
)
"""


def ensure_scraper_tables(engine: Engine) -> None:
    sqlite = engine.dialect.name == "sqlite"
    names = {"schema": "" if sqlite else "market.", "moment": "TEXT" if sqlite else "TIMESTAMPTZ"}
    with engine.begin() as conn:
        for table in (_RECIPES, _QUARANTINE):
            conn.execute(text(table.format(**names)))
