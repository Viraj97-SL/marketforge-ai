"""SPEC-003 section 8: recipes and quarantined jobs, on SQLite and PostgreSQL."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import Engine, text

from marketforge.connectors.recipes import Quarantined, Recipe
from marketforge.memory import postgres as pg
from marketforge.memory.scrape_recipes import RecipeStore, ScrapeSite

Db = tuple[Engine, str]
NOW = datetime(2027, 1, 5, 7, tzinfo=UTC)
A, B = "https://a.test/jobs", "https://b.test/jobs"
RECIPE = Recipe(card="li", title="h3", location="i", link="", posted="", pay="")


@pytest.fixture
def store(db: Db) -> RecipeStore:
    engine, prefix = db
    pg.init_database()  # a second time changes nothing
    with engine.begin() as conn:
        for table in ("scrape_recipes", "quarantined_jobs"):
            conn.execute(text(f"DELETE FROM {prefix}{table}"))
    return RecipeStore()


def rows(db: Db, sql: str) -> list[tuple[object, ...]]:
    engine, prefix = db
    with engine.connect() as conn:
        return [tuple(row) for row in conn.execute(text(sql.format(p=prefix)))]


def test_a_recipe_survives_storage(store: RecipeStore) -> None:
    assert store.add_site("A", A)
    assert not store.add_site("Someone else", A)
    assert store.sites(9) == [ScrapeSite("A", A)]
    store.record_attempt(A, NOW)
    store.save_recipe(A, RECIPE, NOW)
    assert store.sites(9) == [ScrapeSite("A", A, RECIPE, NOW)]
    store.record_attempt(A, None)
    assert store.sites(9)[0].last_attempt_at is None


def test_the_page_that_waited_longest_comes_first(store: RecipeStore) -> None:
    store.add_site("A", A)
    store.add_site("B", B)
    store.record_visit(A, "ok", "", NOW)
    assert [s.page_url for s in store.sites(9)] == [B, A]
    store.record_visit(B, "ok", "", NOW + timedelta(days=1))
    assert [s.page_url for s in store.sites(9)] == [A, B]
    assert len(store.sites(1)) == 1


def test_the_status_follows_the_visits_unless_the_owner_paused_it(
    db: Db, store: RecipeStore
) -> None:
    store.add_site("A", A)
    seen = []
    for outcome in ("empty", "ok", "needs_browser", "failed", "ok"):
        store.record_visit(A, outcome, "why", NOW)
        seen += rows(db, "SELECT status, last_outcome FROM {p}scrape_recipes")
    assert seen == [
        ("new", "empty"),
        ("active", "ok"),
        ("active", "needs_browser"),
        ("failed", "failed"),
        ("active", "ok"),
    ]
    engine, prefix = db
    with engine.begin() as conn:
        conn.execute(text(f"UPDATE {prefix}scrape_recipes SET status = 'paused'"))
    store.record_visit(A, "ok", "", NOW)
    assert store.sites(9) == []


def test_a_job_seen_again_in_quarantine_is_one_row(db: Db, store: RecipeStore) -> None:
    site = ScrapeSite("A", A)
    store.quarantine(site, [], NOW)
    store.quarantine(site, [Quarantined("T", "", "first"), Quarantined("U", "", "x")], NOW)
    store.quarantine(site, [Quarantined("T", "", "second")], NOW + timedelta(days=1))
    assert rows(
        db,
        "SELECT title, reason, first_seen_at = last_seen_at FROM {p}quarantined_jobs"
        " ORDER BY title",
    ) == [("T", "second", False), ("U", "x", True)]
