"""
Every filter value the website sends must keep working.

Taken from Viraj97-SL/marketforge-frontend at 39c97da: src/lib/api.ts, src/lib/roles.ts,
src/app/jobs, src/app/salary, src/app/skills and src/app/career. When the site
sends something new, add it here first.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi.testclient import TestClient

import api.main as main

# src/lib/roles.ts, used by /skills and /salary
ROLE_SLUGS = [
    "ai_engineer",
    "ml_engineer",
    "data_scientist",
    "data_engineer",
    "ai_product_manager",
    "mlops_engineer",
    "research_scientist",
    "nlp_engineer",
    "computer_vision_engineer",
]
# src/app/career/page.tsx, sent as target_role
CAREER_ROLES = [
    "AI Engineer",
    "Machine Learning Engineer",
    "Data Scientist",
    "AI Research Scientist",
    "MLOps Engineer",
    "NLP Engineer",
    "Computer Vision Engineer",
    "Data Engineer",
    "AI Product Manager",
    "AI Safety Researcher",
]
CAREER_LEVELS = ["junior", "mid", "senior", "lead"]


def salary(role: str = "all", level: str = "all", location: str = "all", model: str = "all") -> str:
    return (
        f"/api/v1/market/salary?role_category={role}&experience_level={level}"
        f"&location={location}&work_model={model}"
    )


GET_PATHS = [
    "/api/v1/health",
    "/api/v1/market/snapshot",
    "/api/v1/market/snapshot?week=2026-04-06",
    "/api/v1/market/snapshot-history?weeks=26",
    "/api/v1/market/skills?role_category=all",
    "/api/v1/market/skills?role_category=all&week=latest",
    "/api/v1/market/skills?role_category=all&days=30",
    *(f"/api/v1/market/skills?role_category={role}" for role in ROLE_SLUGS),
    "/api/v1/market/roles",
    "/api/v1/market/roles?days=90",
    "/api/v1/market/trending?days=7",
    "/api/v1/market/skill-cooccurrence?limit=40",
    "/api/v1/market/skill-matrix",
    "/api/v1/market/skill-history?skills=CI%2FCD%2CC%2B%2B%2CNode.js&weeks=8",
    "/api/v1/market/salary-histogram",
    "/api/v1/market/hiring-velocity",
    "/api/v1/market/cities",
    "/api/v1/market/company-mix",
    "/api/v1/market/sponsorship-by-sector",
    "/api/v1/market/research",
    "/api/v1/market/external/vacancy-trend",
    "/api/v1/market/external/sponsor-verification",
    "/api/v1/market/external/salary-benchmark",
    "/api/v1/market/external/graduate-outcomes",
    "/api/v1/market/entry-level/skill-shift",
    "/api/v1/market/entry-level/universal-skills",
    "/api/v1/market/entry-level/company-mix",
    salary(),
    *(salary(role=role) for role in ROLE_SLUGS),
    *(salary(level=level) for level in ("junior", "mid", "senior", "principal")),
    *(
        salary(location=city)
        for city in ("London", "Cambridge", "Oxford", "Manchester", "Edinburgh", "Bristol")
    ),
    *(salary(model=model) for model in ("remote", "hybrid", "onsite")),
    "/api/v1/jobs?page=1&page_size=30",
    *(f"/api/v1/jobs?page=1&page_size=30&role_category={role}" for role in ROLE_SLUGS),
    "/api/v1/jobs?page=1&page_size=30&work_model=remote",
    "/api/v1/jobs?page=1&page_size=30&work_model=hybrid",
    "/api/v1/jobs?page=1&page_size=30&visa_only=true",
    "/api/v1/jobs?page=500&page_size=30",
]


@pytest.mark.parametrize("path", GET_PATHS)
def test_the_site_can_read(client: TestClient, path: str) -> None:
    """404 is right on an empty database. 422 or 500 would break a page."""
    reply = client.get(path)
    assert reply.status_code in (200, 404), reply.text
    if reply.status_code == 404:
        assert reply.json()["code"] == "no_data"


@pytest.fixture
def no_model(monkeypatch: pytest.MonkeyPatch) -> None:
    async def ask(_prompt: str, **_kwargs: Any) -> str:
        return "summary"

    monkeypatch.setattr("marketforge.llm.interactive.ask", ask)
    monkeypatch.setattr(main.limiter, "is_allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(main, "_compute_market_match", lambda *_a: (0.0, {}, 0))


@pytest.mark.usefixtures("no_model")
class TestCareer:
    @pytest.mark.parametrize("role", CAREER_ROLES)
    def test_roles(self, client: TestClient, role: str) -> None:
        profile = {
            "skills": ["Python", "C++"],
            "target_role": role,
            "experience_level": "mid",
            "location": "London",
            "visa_sponsorship": False,
        }
        assert client.post("/api/v1/career/analyse", json=profile).status_code == 200

    @pytest.mark.parametrize("level", CAREER_LEVELS)
    def test_levels(self, client: TestClient, level: str) -> None:
        profile = {
            "skills": ["Python"],
            "target_role": CAREER_ROLES[0],
            "experience_level": level,
            "location": "",
            "visa_sponsorship": True,
            "free_text": "I have led two teams.",
        }
        assert client.post("/api/v1/career/analyse", json=profile).status_code == 200

    @pytest.mark.parametrize("role", CAREER_ROLES)
    def test_cv_roles_pass_validation(self, client: TestClient, role: str) -> None:
        """Without consent the answer is 403, and by then the role was accepted."""
        reply = client.post(
            "/api/v1/career/cv-analyse",
            params={"target_role": role, "consent": "false"},
            files={"cv_file": ("cv.pdf", b"%PDF")},
        )
        assert reply.status_code == 403  # the site turns this into its consent message
        assert isinstance(reply.json()["detail"], str)  # and shows `detail` for a 422

    def test_a_long_role_is_refused(self, client: TestClient) -> None:
        url = "/api/v1/career/cv-analyse"
        files = {"cv_file": ("cv.pdf", b"%PDF")}
        for length, status in ((100, 403), (101, 422)):
            reply = client.post(url, params={"target_role": "x" * length}, files=files)
            assert reply.status_code == status


@pytest.mark.parametrize(
    "query",
    [
        "jobs?page=501",
        "jobs?page=0",
        "jobs?role_category=wizard",
        "jobs?work_model=moon",
        "jobs?experience_level=boss",
        "jobs?source=" + "x" * 51,
        "jobs?source=a%00b",
        "market/salary?role_category=wizard",
        "market/salary?experience_level=boss",
        "market/salary?work_model=moon",
        "market/salary?location=" + "x" * 101,
        "market/salary?location=a%0Ab",
        "market/salary-histogram?location=" + "x" * 101,
        "market/skills?role_category=wizard",
        "market/skills?week=soon",
        "market/skills?days=-1",
        "market/skills?days=99999",
        "market/roles?days=-1",
        "market/trending?days=99999",
        "market/snapshot?week=2026-13-45",
        "market/skill-history?skills=" + "x" * 2_101,
    ],
)
def test_other_values_are_refused(client: TestClient, query: str) -> None:
    assert client.get(f"/api/v1/{query}").status_code == 422


@pytest.mark.parametrize("value", ["", "all"])
def test_no_filter_can_be_written_two_ways(client: TestClient, value: str) -> None:
    names = ("role_category", "work_model", "experience_level")
    for path in ("jobs", "market/salary"):
        reply = client.get(f"/api/v1/{path}", params=dict.fromkeys(names, value))
        assert reply.status_code in (200, 404)


def test_the_last_page_offered_is_one_we_accept(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(main, "MAX_PAGE", 1)
    from sqlalchemy import text

    from marketforge.memory.postgres import get_sync_engine

    with get_sync_engine().begin() as conn:
        for number in range(3):
            conn.execute(
                text(
                    "INSERT INTO jobs "
                    "(job_id, dedup_hash, run_id, title, company, location, source) "
                    "VALUES (:id, :id, 'r', 'ML Engineer', 'Acme', 'London', 'test')"
                ),
                {"id": str(number)},
            )
    reply = client.get("/api/v1/jobs?page_size=1").json()
    assert (reply["total"], reply["pages"]) == (3, 1)
