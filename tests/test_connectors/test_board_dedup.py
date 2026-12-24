"""Near-duplicate checks must not merge separate vacancies on a company's own board."""

from __future__ import annotations

from marketforge.agents.data_collection.dedup_agent import DeduplicationCoordinatorAgent
from marketforge.models.job import RawJob


def job(title: str, source: str, n: int) -> RawJob:
    return RawJob(
        job_id=str(n),
        title=title,
        company="Helsing",
        location=f"London {n}",
        url="https://x.test",
        source=source,
    )


def kept(source: str, *titles: str) -> int:
    jobs = [job(t, source, n) for n, t in enumerate(titles)]
    return len(DeduplicationCoordinatorAgent()._minhash_dedup(jobs)[0])


SIMILAR = (
    "AI Research Engineer - ML & Signal Processing",
    "AI Research Engineer - Reinforcement Learning",
    "AI Research Engineer - GPU Simulation",
)


def test_similar_titles_on_a_company_board_are_all_kept():
    assert kept("ats_direct", *SIMILAR) == 3


def test_same_title_on_a_company_board_is_still_merged():
    assert kept("ats_direct", "ML Engineer", "ML Engineer") == 1


def test_job_site_copies_are_still_merged():
    assert (
        kept("adzuna", "Senior Machine Learning Engineer", "Senior Machine Learning Engineer ") == 1
    )
