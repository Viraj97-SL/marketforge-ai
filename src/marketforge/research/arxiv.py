"""
The newest arXiv papers on a topic.

arXiv asks for at most one request every three seconds, on one connection:
https://info.arxiv.org/help/api/tou.html
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date

import feedparser  # type: ignore[import-untyped]  # it has no type information
import httpx
import structlog

from marketforge.research.store import PAPERS_PER_TOPIC, TOPICS, Paper

logger = structlog.get_logger(__name__)

URL = "https://export.arxiv.org/api/query"
PAUSE_S = 3.1
_TIMEOUT_S = 30.0
_FIELDS = "(cat:cs.LG OR cat:cs.AI OR cat:cs.CL OR cat:cs.CV OR cat:stat.ML OR cat:stat.ME)"
_ID = re.compile(r"/abs/(\d{4}\.\d{4,5})(?:v\d+)?$")
_MAX_TITLE = 300


class ArxivUnavailableError(RuntimeError):
    """No topic could be read."""


@dataclass(frozen=True)
class Found:
    """A paper with the abstract that its summary is written from."""

    paper: Paper
    abstract: str


def query(topic: str) -> str:
    phrases = " OR ".join(f'abs:"{phrase}"' for phrase in TOPICS[topic])
    return f"({phrases}) AND {_FIELDS}"


def parse(feed: str, topic: str) -> list[Found]:
    """Entries with an ID, title and date. Anything else in the feed is skipped."""
    found = []
    for entry in feedparser.parse(feed).entries:
        arxiv_id = _ID.search(entry.get("id", ""))
        title = " ".join(entry.get("title", "").split())[:_MAX_TITLE]
        published = entry.get("published", "")[:10]
        if not (arxiv_id and title and re.fullmatch(r"\d{4}-\d{2}-\d{2}", published)):
            continue
        paper = Paper(arxiv_id[1], title, date.fromisoformat(published), (topic,))
        found.append(Found(paper, " ".join(entry.get("summary", "").split())))
    return found


async def newest(topics: Iterable[str], client: httpx.AsyncClient | None = None) -> list[Found]:
    """The newest papers for each topic. Raises when no topic could be read."""
    found: list[Found] = []
    read = 0
    async with client or httpx.AsyncClient(timeout=_TIMEOUT_S) as web:
        for number, topic in enumerate(topics):
            if number:
                await asyncio.sleep(PAUSE_S)
            try:
                reply = await web.get(
                    URL,
                    params={
                        "search_query": query(topic),
                        "max_results": PAPERS_PER_TOPIC,
                        "sortBy": "submittedDate",
                        "sortOrder": "descending",
                    },
                )
                reply.raise_for_status()
            except httpx.HTTPError as exc:
                logger.warning("research.topic_failed", topic=topic, error=type(exc).__name__)
                continue
            read += 1
            found.extend(parse(reply.text, topic))
    if not read:
        raise ArxivUnavailableError("arXiv answered for no topic")
    return found
