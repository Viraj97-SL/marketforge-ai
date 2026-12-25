"""Stored recipes, one per careers page, and the jobs that failed a check."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

import structlog
from sqlalchemy import text

from marketforge.connectors.ids import stable_job_id
from marketforge.connectors.recipes import Quarantined, Recipe
from marketforge.memory import postgres

logger = structlog.get_logger(__name__)


@dataclass(frozen=True)
class ScrapeSite:
    company: str
    page_url: str
    recipe: Recipe | None = None
    last_attempt_at: datetime | None = None  # the last model call, whatever came of it


def _moment(value: Any) -> datetime | None:
    if value is None:
        return None
    found = value if isinstance(value, datetime) else datetime.fromisoformat(str(value))
    return found if found.tzinfo else found.replace(tzinfo=UTC)


def _recipe(stored: str | None, page_url: str) -> Recipe | None:
    try:
        return Recipe.model_validate(json.loads(stored)) if stored else None
    except ValueError:  # also what pydantic raises
        logger.warning("scrape_recipes.unusable", page=page_url)
        return None


class RecipeStore:
    def __init__(self) -> None:
        self._engine = postgres.get_sync_engine()
        schema = "" if self._engine.dialect.name == "sqlite" else "market."
        self._recipes, self._quarantine = f"{schema}scrape_recipes", f"{schema}quarantined_jobs"

    def _run(self, sql: str, params: Any) -> int:
        with self._engine.begin() as conn:
            return conn.execute(text(sql), params).rowcount

    def add_site(self, company: str, page_url: str) -> bool:
        """Queue a careers page. A page that is known stays as it is."""
        return bool(
            self._run(
                f"INSERT INTO {self._recipes} (page_url, company) VALUES (:url, :company)"
                " ON CONFLICT (page_url) DO NOTHING",
                {"url": page_url, "company": company},
            )
        )

    def sites(self, limit: int) -> list[ScrapeSite]:
        """Pages to visit: those never visited first, then the longest ago."""
        with self._engine.connect() as conn:
            rows = conn.execute(
                text(f"""
                    SELECT company, page_url, recipe, last_attempt_at FROM {self._recipes}
                    WHERE status <> 'paused'
                    ORDER BY CASE WHEN last_visit_at IS NULL THEN 0 ELSE 1 END,
                             last_visit_at, page_url
                    LIMIT :limit
                """),
                {"limit": limit},
            ).all()
        return [
            ScrapeSite(
                row.company,
                row.page_url,
                _recipe(row.recipe, row.page_url),
                _moment(row.last_attempt_at),
            )
            for row in rows
        ]

    def record_attempt(self, page_url: str, now: datetime | None) -> None:
        """Written before the model is called, so that a crash uses up the attempt too."""
        self._run(
            f"UPDATE {self._recipes} SET last_attempt_at = :now WHERE page_url = :url",
            {"now": now.isoformat() if now else None, "url": page_url},
        )

    def save_recipe(self, page_url: str, recipe: Recipe, now: datetime) -> None:
        self._run(
            f"UPDATE {self._recipes} SET recipe = :recipe, learned_at = :now WHERE page_url = :url",
            {"recipe": recipe.model_dump_json(), "now": now.isoformat(), "url": page_url},
        )

    def record_visit(self, page_url: str, outcome: str, reason: str, now: datetime) -> None:
        self._run(
            f"""
            UPDATE {self._recipes}
            SET last_visit_at = :now, last_outcome = :outcome, reason = :reason,
                status = CASE WHEN status = 'paused' THEN 'paused'
                              WHEN :outcome = 'ok' THEN 'active'
                              WHEN :outcome = 'failed' THEN 'failed'
                              ELSE status END
            WHERE page_url = :url
            """,
            {"now": now.isoformat(), "outcome": outcome, "reason": reason[:500], "url": page_url},
        )

    def quarantine(self, site: ScrapeSite, jobs: Sequence[Quarantined], now: datetime) -> None:
        params = [
            {
                "id": stable_job_id("q", f"{site.page_url}|{job.title}|{job.location}"),
                "company": site.company,
                "url": site.page_url,
                "title": job.title,
                "location": job.location,
                "reason": job.reason,
                "now": now.isoformat(),
            }
            for job in jobs
        ]
        if params:
            self._run(
                f"""
                INSERT INTO {self._quarantine}
                    (id, company, page_url, title, location, reason, first_seen_at, last_seen_at)
                VALUES (:id, :company, :url, :title, :location, :reason, :now, :now)
                ON CONFLICT (id) DO UPDATE
                SET reason = EXCLUDED.reason, last_seen_at = EXCLUDED.last_seen_at
                """,
                params,
            )
