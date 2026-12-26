"""Topics from job adverts, and the papers found for them."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, timedelta
from typing import Any

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine

from marketforge.connectors.adverts import shown_jobs
from marketforge.memory.skill_rows import found_skills

WINDOW_DAYS = 90  # adverts and papers from before that are left out
MIN_ADVERTS = 5  # fewer adverts say too little to call it a topic of the market
MAX_TOPICS = 12
PAPERS_PER_TOPIC = 5

# Research topics among the skills that we count, with the phrases to look for in a
# title: an abstract often names a topic in passing. Tools and general terms such as
# "Python" or "Generative AI" are left out, because papers are not about them.
TOPICS: dict[str, tuple[str, ...]] = {
    "RAG": ("retrieval augmented generation", "RAG"),
    "Multi-agent systems": ("multi-agent", "LLM agents"),
    "Fine-tuning": ("fine-tuning",),
    "Reinforcement learning": ("reinforcement learning",),
    "RLHF": ("RLHF", "human feedback"),
    "Computer Vision": ("computer vision", "object detection", "image segmentation"),
    "NLP": ("natural language processing", "NLP"),
    "AI safety": ("AI safety", "LLM safety", "jailbreak"),
    "Causal inference": ("causal inference",),
    "Time series": ("time series",),
    "A/B testing": ("A/B testing", "online experiments"),
    "Prompt engineering": ("prompt engineering", "prompt optimization"),
    "Federated learning": ("federated learning",),
    "Speech recognition": ("speech recognition",),
}

_TABLE = """
CREATE TABLE IF NOT EXISTS {prefix}research_papers (
    arxiv_id     TEXT PRIMARY KEY,
    title        TEXT NOT NULL,
    published_at DATE NOT NULL,
    topics       TEXT NOT NULL,
    summary      TEXT,
    checked_at   {moment} NOT NULL
)
"""


@dataclass(frozen=True)
class Paper:
    """One paper. `summary` is written by a model and may be missing."""

    arxiv_id: str
    title: str
    published: date
    topics: tuple[str, ...]
    summary: str | None = None

    @property
    def link(self) -> str:
        return f"https://arxiv.org/abs/{self.arxiv_id}"


def _is_sqlite(conn: Connection | Engine) -> bool:
    return conn.dialect.name == "sqlite"


def _prefix(conn: Connection | Engine) -> str:
    return "" if _is_sqlite(conn) else "market."


def ensure_research_table(engine: Engine) -> None:
    moment = "TEXT" if _is_sqlite(engine) else "TIMESTAMPTZ"
    with engine.begin() as conn:
        conn.execute(text(_TABLE.format(prefix=_prefix(engine), moment=moment)))


def demand(conn: Connection) -> dict[str, int]:
    """Number of recent adverts for each topic, most first. Topics with too few are left out."""
    sqlite = _is_sqlite(conn)
    scraped = "DATE(j.scraped_at)" if sqlite else "j.scraped_at::date"
    names = {f"t{i}": topic for i, topic in enumerate(TOPICS)}
    rows = conn.execute(
        text(f"""
            SELECT s.skill, COUNT(DISTINCT s.job_id) AS adverts
            FROM {found_skills(sqlite)} s
            JOIN {shown_jobs(sqlite)} j ON j.job_id = s.job_id
            WHERE s.skill IN (:{", :".join(names)})
              AND COALESCE(j.posted_date, {scraped}) >= :since
            GROUP BY s.skill HAVING COUNT(DISTINCT s.job_id) >= :least
            ORDER BY adverts DESC, s.skill LIMIT :most
        """),
        {
            **names,
            "since": str(date.today() - timedelta(days=WINDOW_DAYS)),
            "least": MIN_ADVERTS,
            "most": MAX_TOPICS,
        },
    )
    return {skill: adverts for skill, adverts in rows}


def save(engine: Engine, papers: Iterable[Paper]) -> None:
    """Add papers, or update their topics. A summary that exists is kept."""
    table = f"{_prefix(engine)}research_papers"
    with engine.begin() as conn:
        for paper in papers:
            conn.execute(
                text(f"""
                    INSERT INTO {table}
                        (arxiv_id, title, published_at, topics, summary, checked_at)
                    VALUES (:id, :title, :published, :topics, :summary, :now)
                    ON CONFLICT (arxiv_id) DO UPDATE SET
                        title = EXCLUDED.title, topics = EXCLUDED.topics,
                        summary = COALESCE({table}.summary, EXCLUDED.summary),
                        checked_at = EXCLUDED.checked_at
                """),
                {
                    "id": paper.arxiv_id,
                    "title": paper.title,
                    "published": str(paper.published),
                    "topics": json.dumps(paper.topics),
                    "summary": paper.summary,
                    "now": datetime.now(UTC).isoformat(),
                },
            )


def load(conn: Connection) -> tuple[list[Paper], str | None]:
    """Stored papers of the last months, newest first, and the day they were last checked."""
    rows = conn.execute(
        text(f"""
            SELECT arxiv_id, title, published_at, topics, summary, checked_at
            FROM {_prefix(conn)}research_papers
            WHERE published_at >= :since ORDER BY published_at DESC, arxiv_id DESC
        """),
        {"since": str(date.today() - timedelta(days=WINDOW_DAYS))},
    ).all()
    papers = [
        Paper(
            row[0], row[1], date.fromisoformat(str(row[2])[:10]), tuple(json.loads(row[3])), row[4]
        )
        for row in rows
    ]
    return papers, max((str(row[5])[:10] for row in rows), default=None)


def without_known_summary(conn: Connection, papers: list[Paper]) -> list[Paper]:
    """The papers that still need a summary."""
    known = {paper.arxiv_id for paper in load(conn)[0] if paper.summary}
    return [paper for paper in papers if paper.arxiv_id not in known]


def merged(papers: Iterable[Paper]) -> list[Paper]:
    """Each paper once, with every topic it was found under."""
    found: dict[str, Paper] = {}
    for paper in papers:
        before = found.get(paper.arxiv_id)
        topics = tuple(dict.fromkeys((*(before.topics if before else ()), *paper.topics)))
        found[paper.arxiv_id] = replace(paper, topics=topics)
    return list(found.values())


def page(conn: Connection) -> dict[str, Any] | None:
    """What the website shows, or None before the first collection."""
    papers, checked = load(conn)
    if not papers:
        return None
    topics = [
        {
            "topic": topic,
            "adverts": adverts,
            "papers": [
                {
                    "title": paper.title,
                    "link": paper.link,
                    "published": str(paper.published),
                    "ai_summary": paper.summary,
                }
                for paper in papers
                if topic in paper.topics
            ][:PAPERS_PER_TOPIC],
        }
        for topic, adverts in demand(conn).items()
    ]
    return {
        "topics": [topic for topic in topics if topic["papers"]],
        "advert_window_days": WINDOW_DAYS,
        "papers_checked_on": checked,
    }
