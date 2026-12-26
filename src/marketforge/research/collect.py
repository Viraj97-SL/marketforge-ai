"""The weekly job: find new papers on topics that adverts name, and summarise them."""

from __future__ import annotations

from dataclasses import replace

import structlog
from sqlalchemy.engine import Engine

from marketforge.research import arxiv, store
from marketforge.research.summary import summaries

logger = structlog.get_logger(__name__)


async def collect(engine: Engine) -> int:
    """Returns the number of papers saved. Raises when arXiv could not be read at all."""
    with engine.connect() as conn:
        topics = list(store.demand(conn))
    if not topics:
        logger.warning("research.no_topics")
        return 0
    found = await arxiv.newest(topics)
    papers = store.merged(item.paper for item in found)
    with engine.connect() as conn:
        new = {paper.arxiv_id for paper in store.without_known_summary(conn, papers)}
    abstracts = {item.paper.arxiv_id: item for item in found}
    written = await summaries([abstracts[paper_id] for paper_id in abstracts if paper_id in new])
    store.save(engine, (replace(p, summary=written.get(p.arxiv_id)) for p in papers))
    logger.info(
        "research.done",
        topics=len(topics),
        papers=len(papers),
        new=len(new),
        summaries=len(written),
    )
    return len(papers)
