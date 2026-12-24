"""SPEC-001 FR-1 to FR-5 and FR-11: company boards, UK check, title check, IDs."""

from __future__ import annotations

import subprocess
import sys

import httpx
import pytest

from marketforge.connectors.ats import BOARDS, Board, board_url, parse_board
from marketforge.connectors.ids import stable_job_id
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.nlp.taxonomy import is_ai_ml_title

GH = Board("greenhouse", "acme", "Acme AI")
LV = Board("lever", "acme", "Acme AI")
ASH = Board("ashby", "acme", "Acme AI")


def gh_job(**over):
    return {
        "id": 1,
        "title": "Machine Learning Engineer",
        "location": {"name": "London, UK"},
        "absolute_url": "https://job-boards.greenhouse.io/acme/jobs/1",
        "first_published": "2026-12-01T08:12:57-04:00",
        "content": "&lt;p&gt;Build &amp;amp; ship LLMs&lt;/p&gt;",
        **over,
    }


def lv_job(**over):
    return {
        "id": "a-1",
        "text": "ML Engineer",
        "country": "GB",
        "workplaceType": "hybrid",
        "categories": {
            "location": "London, United Kingdom",
            "allLocations": ["London, United Kingdom"],
        },
        "createdAt": 1711403416463,
        "descriptionPlain": "Build models",
        "lists": [{"text": "You have", "content": "<li>PyTorch</li>"}],
        "hostedUrl": "https://jobs.lever.co/acme/a-1",
        **over,
    }


def ash_job(**over):
    return {
        "id": "b-1",
        "title": "Senior Machine Learning Engineer ",
        "location": "London",
        "address": {"postalAddress": {"addressCountry": "United Kingdom"}},
        "secondaryLocations": [],
        "publishedAt": "2026-08-14T20:31:14.480+00:00",
        "isListed": True,
        "isRemote": True,
        "workplaceType": "Hybrid",
        "descriptionPlain": "Build models",
        "jobUrl": "https://jobs.ashbyhq.com/acme/b-1",
        **over,
    }


def salary(currency="GBP", interval="1 YEAR", low=80000, high=100000):
    return {
        "compensation": {
            "summaryComponents": [
                {"compensationType": "EquityPercentage", "minValue": 1},
                {
                    "compensationType": "Salary",
                    "interval": interval,
                    "currencyCode": currency,
                    "minValue": low,
                    "maxValue": high,
                },
            ]
        }
    }


class TestParsers:
    def test_greenhouse_fields_come_from_the_source(self):
        [job] = parse_board(GH, {"jobs": [gh_job()]})
        assert (job.job_id, job.company, job.location) == ("gh_1", "Acme AI", "London, UK")
        assert str(job.posted_date) == "2026-12-01"
        assert job.description == "Build & ship LLMs"

    def test_lever_location_is_not_the_workplace_type(self):
        [job] = parse_board(LV, [lv_job()])
        assert job.location == "London, United Kingdom"
        assert job.work_model == "hybrid"
        assert "PyTorch" in job.description

    def test_ashby_hybrid_job_flagged_remote_stays_hybrid(self):
        [job] = parse_board(ASH, {"jobs": [ash_job()]})
        assert job.work_model == "hybrid"
        assert job.title == "Senior Machine Learning Engineer"

    def test_unlisted_ashby_job_is_skipped(self):
        assert parse_board(ASH, {"jobs": [ash_job(isListed=False)]}) == []

    def test_ashby_gbp_range_is_stored(self):
        [job] = parse_board(ASH, {"jobs": [ash_job(**salary())]})
        assert (job.salary_min, job.salary_max, job.salary_currency) == (80000, 100000, "GBP")

    def test_usd_range_is_never_stored_as_gbp(self):
        [job] = parse_board(ASH, {"jobs": [ash_job(**salary(currency="USD"))]})
        assert job.salary_currency == "USD"

    def test_hourly_pay_is_not_stored_as_a_salary(self):
        [job] = parse_board(ASH, {"jobs": [ash_job(**salary(interval="1 HOUR", low=40, high=60))]})
        assert job.salary_min is None

    def test_lever_yearly_range(self):
        pay = {"currency": "GBP", "interval": "per-year-salary", "min": 70000, "max": 90000}
        [job] = parse_board(LV, [lv_job(salaryRange=pay)])
        assert (job.salary_min, job.salary_max) == (70000, 90000)

    def test_pounds_in_text_are_gbp_even_when_dollars_are_mentioned(self):
        text = "We raised $100M. Salary £80,000 - £100,000."
        [job] = parse_board(GH, {"jobs": [gh_job(content=text)]})
        assert (job.salary_min, job.salary_currency) == (80000, "GBP")

    @pytest.mark.parametrize(
        "text",
        [
            "Up to £500 home office budget.",
            "We have raised from £25 million.",
            "Salary aside, you get up to £2,000 training allowance per year.",
            "Our salary data covers £5bn of payroll.",
        ],
    )
    def test_other_sums_are_not_salaries(self, text):
        [job] = parse_board(GH, {"jobs": [gh_job(content=text)]})
        assert job.salary_min is None

    def test_one_bad_posting_does_not_lose_the_others(self):
        assert len(parse_board(GH, {"jobs": [{"id": 9}, gh_job()]})) == 1

    def test_impossible_timestamp_skips_only_that_posting(self):
        assert len(parse_board(LV, [lv_job(id="x", createdAt=10**30), lv_job()])) == 1

    @pytest.mark.parametrize(
        "board,payload",
        [
            (GH, {"error": "x"}),
            (GH, []),
            (LV, {"ok": False}),
            (ASH, {"jobs": [{"id": 1}]}),
        ],
    )
    def test_changed_response_shape_is_an_error_not_an_empty_board(self, board, payload):
        with pytest.raises(ValueError):
            parse_board(board, payload)


class TestUkLocation:
    @pytest.mark.parametrize(
        "text,country",
        [
            ("London", None),
            ("London, UK", None),
            ("Remote (UK)", None),
            ("Remote", "GB"),
            ("Remote - EMEA", None),
            ("London, New York, NY", None),
            ("New York or London", None),
            ("Cambridge", "United Kingdom"),
            ("San Francisco, London, UK", None),
            ("London, Canada Water", None),
            ("Remote - UK, US", None),
            ("Edinburgh/Paris", None),
            ("Reading", None),
        ],
    )
    def test_uk(self, text, country):
        assert uk_location([Place(text, country)])

    @pytest.mark.parametrize(
        "text,country",
        [
            ("New York", None),
            ("Remote (US)", None),
            ("Cambridge, MA", None),
            ("Cambridge, MA 02139", None),
            ("Cambridge (Massachusetts)", None),
            ("London, Ontario", None),
            ("London, ON, Canada", None),
            ("Cambridge", "United States"),
            ("Remote", None),
            ("", None),
            ("Birmingham, AL", None),
            ("East London, South Africa", None),
            ("New London, CT", None),
            ("Remote - US East", "USA"),
            ("Ukraine", None),
        ],
    )
    def test_not_uk(self, text, country):
        assert uk_location([Place(text, country)]) is None

    def test_uk_office_among_several_is_the_one_shown(self):
        places = [Place("Berlin", "Germany"), Place("London", "United Kingdom")]
        assert uk_location(places) == "London"

    def test_bare_remote_with_uk_country_says_so(self):
        assert uk_location([Place("Remote", "United Kingdom")]) == "Remote, UK"


class TestTitles:
    @pytest.mark.parametrize(
        "title",
        [
            "Machine Learning Engineer",
            "Senior ML Engineer (London)",
            "AI Product Manager",
            "Data Scientist, Marketing",
            "Machine Learning Engineer - Sales Tooling",
            "Research Engineer, Post-training",
            "Software Engineer, AI Platform",
            "MLOps Lead",
            "Machine Learning Engineer, Talent Partnerships",
        ],
    )
    def test_ai_roles(self, title):
        assert is_ai_ml_title(title)

    @pytest.mark.parametrize(
        "title",
        [
            "Account Executive",
            "Account Executive, Machine Learning",
            "AI Account Executive",
            "Talent Partner - AI Research",
            "Recruiter, Machine Learning",
            "Legal Counsel, AI",
            "Product Marketing Manager, AI",
            "Executive Assistant to Head of AI",
            "Software Engineer",
            "Office Manager",
            "",
            "Head of Sales (AI)",
        ],
    )
    def test_other_roles(self, title):
        assert not is_ai_ml_title(title)

    def test_description_mentioning_llms_does_not_rescue_a_sales_role(self):
        jobs = [gh_job(id=1), gh_job(id=2, title="Account Executive")]
        assert [j.job_id for j in parse_board(GH, {"jobs": jobs})] == ["gh_1"]


class TestIds:
    def test_same_id_in_two_separate_processes(self):
        code = (
            "from marketforge.connectors.ids import stable_job_id;"
            "print(stable_job_id('sb', 'https://x.test/1'))"
        )
        runs = {
            subprocess.run(
                [sys.executable, "-c", code], capture_output=True, text=True, check=True
            ).stdout.strip()
            for _ in range(2)
        }
        assert runs == {stable_job_id("sb", "https://x.test/1")}


class TestCompanyList:
    def test_no_duplicates(self):
        assert len({b.key for b in BOARDS}) == len(BOARDS)

    @pytest.mark.parametrize("name", ["../admin", "a/b", "a..b", "", "a b", "x?y=1"])
    def test_unsafe_names_are_refused(self, name):
        with pytest.raises(ValueError):
            Board("lever", name, "X")


class TestAgent:
    async def test_documented_urls_and_a_404_does_not_stop_the_others(self, monkeypatch):
        from marketforge.agents.data_collection import additional_agents as mod
        from marketforge.agents.data_collection.source_health import classify, collect_fetches

        gone = Board("greenhouse", "gone", "Gone")
        seen: list[str] = []

        def handler(request: httpx.Request) -> httpx.Response:
            seen.append(str(request.url))
            path = request.url.path
            if "gone" in path:
                return httpx.Response(404)
            if "lever" in request.url.host:
                return httpx.Response(200, json=[lv_job()])
            if "ashby" in request.url.host:
                return httpx.Response(200, json={"jobs": [ash_job()]})
            return httpx.Response(200, json={"jobs": [gh_job()]})

        monkeypatch.setattr(mod, "BOARDS", (gone, GH, LV, ASH))
        monkeypatch.setattr(mod, "_ATS_TRANSPORT", httpx.MockTransport(handler))
        agent = mod.ATSDirectDeepAgent()
        with collect_fetches() as fetches:
            result = await agent.execute(await agent.plan({}, {}), {})

        assert len(result["jobs"]) == 3
        assert set(seen) == {board_url(b) for b in (gone, GH, LV, ASH)}
        outcome = classify(3, fetches)
        assert outcome.status == "partial"
        assert "greenhouse:gone" in outcome.reason
