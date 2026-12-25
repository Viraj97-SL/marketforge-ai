"""SPEC-003 FR-1: Workable boards. Replies are invented, in the live feed's shape."""

from __future__ import annotations

from typing import Any

import pytest

from marketforge.connectors.ats import BOARDS, Board, board_url, parse_board
from marketforge.models.job import RawJob

WK = Board("workable", "acme-1", "Acme AI")


def office(
    country: str | None = "United Kingdom",
    code: str = "GB",
    city: str | None = "London",
    hidden: bool = False,
) -> dict[str, Any]:
    return {
        "country": country,
        "countryCode": code,
        "city": city,
        "region": None,
        "hidden": hidden,
    }


def wk_job(**over: Any) -> dict[str, Any]:
    return {
        "title": "Machine Learning Engineer",
        "shortcode": "ABC123",
        "url": "https://apply.workable.com/j/ABC123",
        "published_on": "2025-06-06",
        "country": "United Kingdom",
        "city": "London",
        "state": "England",
        "telecommuting": False,
        "description": "<p>Build &amp; ship LLMs</p>",
        "locations": [office()],
        **over,
    }


def only(**over: Any) -> RawJob | None:
    """The single job parsed from one posting, or None when it was not kept."""
    jobs = parse_board(WK, {"name": "Acme", "jobs": [wk_job(**over)]})
    return jobs[0] if jobs else None


def abroad(country: str | None, city: str | None, code: str = "XX", **over: Any) -> RawJob | None:
    return only(country=country, city=city, locations=[office(country, code, city)], **over)


def test_url_is_the_public_widget_feed() -> None:
    assert board_url(WK) == (
        "https://apply.workable.com/api/v1/widget/accounts/acme-1?details=true"
    )


def test_fields_come_from_the_source() -> None:
    job = only()
    assert (job.job_id, job.company, job.location) == ("wk_ABC123", "Acme AI", "London")
    assert job.url == "https://apply.workable.com/j/ABC123"
    assert str(job.posted_date) == "2025-06-06"
    assert job.description == "Build & ship LLMs"
    assert job.work_model == "unknown"


def test_only_uk_jobs_are_kept() -> None:
    berlin = wk_job(
        shortcode="B", country="Germany", city="Berlin", locations=[office("Germany", "DE")]
    )
    remote = wk_job(
        shortcode="R", city="", telecommuting=True, locations=[office(city="", hidden=True)]
    )
    jobs = parse_board(WK, {"jobs": [wk_job(), berlin, remote]})
    assert [(j.job_id, j.location) for j in jobs] == [
        ("wk_ABC123", "London"),
        ("wk_R", "Remote, UK"),
    ]
    assert jobs[1].work_model == "remote"


@pytest.mark.parametrize(
    "country,city",
    [
        ("Canada", "London"),
        ("United States", "Cambridge"),
        ("Australia", "Sydney"),
        ("", "London, Ontario"),
        (None, "Cambridge, MA"),
        (None, "Remote (US)"),
        (None, None),
    ],
)
def test_places_that_only_look_british_are_rejected(country: str | None, city: str | None) -> None:
    assert abroad(country, city) is None


def test_state_name_containing_wales_is_not_the_uk() -> None:
    assert abroad("Australia", "", state="New South Wales") is None


def test_remote_job_in_another_country_is_not_open_to_the_uk() -> None:
    assert abroad("United States", "", telecommuting=True) is None


def test_blank_city_says_uk() -> None:
    assert only(city="", locations=[office(city="")]).location == "UK"


def test_uk_office_among_several_is_the_one_shown() -> None:
    job = only(
        country="Germany",
        city="Berlin",
        locations=[office("Germany", "DE", "Berlin"), office(city="Leeds")],
    )
    assert job.location == "Leeds"


def test_office_the_company_hides_does_not_make_a_job_british() -> None:
    hidden_uk = office(city="Leeds", hidden=True)
    assert only(country="Germany", city="Berlin", locations=[hidden_uk]) is None


def test_country_code_is_used_when_the_country_name_is_missing() -> None:
    assert only(country=None, city=None, locations=[office(None, "GB", "York")]).location == "York"


def test_escaped_markup_becomes_text() -> None:
    assert only(description="&lt;b&gt;R&amp;amp;D&lt;/b&gt; team").description == "R&D team"


@pytest.mark.parametrize("link", ["javascript:alert(1)", "ftp://x.test/1"])
def test_link_that_is_not_a_web_address_is_dropped(link: str) -> None:
    assert only(url=link).url == ""


@pytest.mark.parametrize(
    "text,expected",
    [
        ("Salary £80,000 - £100,000.", (80000, 100000)),
        ("Salary $180,000 - $200,000.", (None, None)),
        ("Salary £4,000 - £5,000 per month.", (None, None)),
    ],
)
def test_pay_is_read_from_the_text_only_when_yearly_pounds(
    text: str, expected: tuple[int | None, int | None]
) -> None:
    job = only(description=text)
    assert (job.salary_min, job.salary_max) == expected


@pytest.mark.parametrize("missing", ["description", "published_on", "locations", "state"])
def test_missing_optional_field_keeps_the_job(missing: str) -> None:
    posting = wk_job()
    del posting[missing]
    assert len(parse_board(WK, {"jobs": [posting]})) == 1


@pytest.mark.parametrize("bad", [{"shortcode": "X"}, None, "text", wk_job(title=None)])
def test_one_bad_posting_does_not_lose_the_others(bad: Any) -> None:
    assert [j.job_id for j in parse_board(WK, {"jobs": [bad, wk_job()]})] == ["wk_ABC123"]


@pytest.mark.parametrize("payload", [[], {"error": "x"}, {"jobs": None}, "x", {"jobs": [{}]}])
def test_changed_response_shape_is_an_error(payload: Any) -> None:
    with pytest.raises(ValueError):
        parse_board(WK, payload)


def test_company_with_no_vacancies_is_not_an_error() -> None:
    assert parse_board(WK, {"name": "Acme", "jobs": []}) == []


def test_new_boards_are_listed() -> None:
    keys = {b.key: b for b in BOARDS}
    assert keys["workable:luminance-1"].company == "Luminance"
    assert keys["ashby:cleo-2"].company == keys["greenhouse:cleo"].company == "Cleo"
