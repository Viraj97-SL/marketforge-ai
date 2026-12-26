"""SPEC-003 FR-4 and FR-5: board names in web pages, careers links and company names."""

from __future__ import annotations

import pytest

from marketforge.connectors.ats import Board
from marketforge.connectors.board_links import (
    careers_links,
    find_boards,
    is_careers_address,
    listing_links,
    same_site,
    web_url,
)
from marketforge.connectors.company_names import compare, compare_board_name

HOME = "https://acme.test/"


def keys(markup: str, url: str = HOME) -> list[str]:
    return [board.key for board in find_boards(markup, url)]


@pytest.mark.parametrize(
    ("link", "key"),
    [
        ("https://boards.greenhouse.io/acme", "greenhouse:acme"),
        ("https://job-boards.greenhouse.io/acme/jobs/123", "greenhouse:acme"),
        ("https://job-boards.eu.greenhouse.io/acme", "greenhouse:acme"),
        ("https://boards.greenhouse.io/embed/job_board?for=acme", "greenhouse:acme"),
        ("https://boards.greenhouse.io/embed/job_board/js?for=acme&amp;b=1", "greenhouse:acme"),
        ("https://boards-api.greenhouse.io/v1/boards/acme/jobs", "greenhouse:acme"),
        ("https://www.acme.test/jobs/acmeltd/ml-engineer/?gh_jid=49834", "greenhouse:acmeltd"),
        (
            "https://acme.test/careers/acmeltd/ml-engineer?a=1&amp;gh_jid=49834",
            "greenhouse:acmeltd",
        ),
        ("https://jobs.lever.co/acme/4f2a", "lever:acme"),
        ("https://api.lever.co/v0/postings/acme?mode=json", "lever:acme"),
        ("https://jobs.ashbyhq.com/acme/embed", "ashby:acme"),
        ("https://api.ashbyhq.com/posting-api/job-board/acme", "ashby:acme"),
        ("//apply.workable.com/luminance-1/", "workable:luminance-1"),
        ("https://apply.workable.com/api/v1/widget/accounts/luminance-1", "workable:luminance-1"),
        ("https://www.workable.com/api/accounts/luminance-1", "workable:luminance-1"),
        ("https://acme.workable.com/jobs", "workable:acme"),
        ("https://careers.smartrecruiters.com/Acme2", "smartrecruiters:Acme2"),
        ("https://jobs.smartrecruiters.com/Acme2/74400-ml", "smartrecruiters:Acme2"),
        (
            "https://jobs.smartrecruiters.com/oneclick-ui/company/Acme2/publication/1",
            "smartrecruiters:Acme2",
        ),
        ("https://api.smartrecruiters.com/v1/companies/Acme2/postings", "smartrecruiters:Acme2"),
        ("https://acme.recruitee.com/o/ml", "recruitee:acme"),
        ("https://acme.jobs.personio.de/job/1", "personio:acme"),
        ("https://acme.jobs.personio.com", "personio:acme"),
        ("https://acme.teamtailor.com/jobs", "teamtailor:acme"),
        ("https://acme.na.teamtailor.com/jobs", "teamtailor:acme.na.teamtailor.com"),
    ],
)
def test_each_kind_of_link(link: str, key: str) -> None:
    assert keys(f'<a href="{link}">Jobs</a>') == [key]


@pytest.mark.parametrize(
    "link",
    [
        "https://boards.greenhouse.io/embed/job_board",
        "https://boards.greenhouse.io/embed/job_board/js",
        "https://boards.greenhouse.io/v1/",
        "https://greenhouse.io/embed",
        "https://greenhouse.io/v1",
        "https://boards.greenhouse.io/embed/job_board?for=",
        "https://boards.greenhouse.io/",
        "https://www.greenhouse.io/acme",
        "https://apply.workable.com/j/ABC123",
        "https://apply.workable.com/static/app.js",
        "https://apply.workable.com/favicon.ico",
        "https://www.workable.com/pricing",
        "https://help.workable.com/x",
        "https://jobs.lever.co/${company}",
        "https://www.recruitee.com",
        "https://app.teamtailor.com/x",
        "https://a.b.recruitee.com/",
        "https://jobs.lever.co.evil.test/acme",
        "https://evil.test/?u=jobs.lever.co/acme",
        "https://jobs.lever.co/%2e%2e",
        "https://acme.test/jobs/ml-engineer?gh_jid=49834",
        "https://acme.test/jobs/acmeltd/ml-engineer",
        "https://acme.test/blog/acmeltd/ml-engineer?gh_jid=49834",
    ],
)
def test_links_that_name_no_company(link: str) -> None:
    assert keys(f'<a href="{link}">Jobs</a>') == []


def test_boards_in_scripts_and_broken_html_are_found_once() -> None:
    page = (
        r'<div <<a href=x"><script>var u="https:\/\/jobs.lever.co\/acme";'
        r'v="https:\u002F\u002Fjobs.lever.co\u002FACME"</script><iframe src="//jobs.ashbyhq.com/b'
    )
    assert keys(page) == ["lever:acme", "ashby:b"]


def test_a_redirect_to_the_board_itself_is_enough() -> None:
    assert keys("<p>All jobs</p>", "https://jobs.lever.co/acme") == ["lever:acme"]


def test_teamtailor_on_the_companys_own_domain() -> None:
    page = '<script src="https://scripts.teamtailor-cdn.com/x.js"></script>'
    assert keys(page, "https://careers.acme.test/") == ["teamtailor:careers.acme.test"]
    assert keys(page, "https://acme.teamtailor.com/") == ["teamtailor:acme"]


def test_careers_links_stay_on_the_site_and_start_with_the_general_ones() -> None:
    page = """
        <a href="/careers/roles/ml-engineer">ML</a><a href="/careers#top">Careers</a>
        <a href="/team">We're hiring</a><a href="https://jobs.acme.test/">Open roles</a>
        <a href="https://other.test/careers">Partner</a><a href="mailto:jobs@acme.test">x</a>
        <a href="/blog">Blog</a><a href="http://[bad/careers">x</a><a href="/careers">Again</a>
        <a href="https://acme.test.evil.test/careers">x</a>
    """
    assert careers_links(page, "https://www.acme.test/") == [
        "https://jobs.acme.test/",
        "https://www.acme.test/careers",
        "https://www.acme.test/team",
        "https://www.acme.test/careers/roles/ml-engineer",
    ]


def test_the_page_that_lists_jobs_comes_first_and_translations_last() -> None:
    markup = "".join(
        f'<a href="{path}">{label}</a>'
        for path, label in [
            ("/es/careers", "Empleo"),
            ("/careers/life-at-acme", "Life at Acme"),
            ("/careers", "Careers"),
            ("/about/careers/open-roles/", "See them"),
            ("/company/careers/all", "Open opportunities"),
            ("/gb/en/careers", "UK"),
            ("/es/jobs", "Open roles"),
        ]
    )
    assert careers_links(markup, HOME) == [
        "https://acme.test/careers",
        "https://acme.test/careers/life-at-acme",
        "https://acme.test/about/careers/open-roles/",
        "https://acme.test/company/careers/all",
        "https://acme.test/gb/en/careers",
        "https://acme.test/es/careers",
        "https://acme.test/es/jobs",
    ]
    assert listing_links(markup, HOME) == [
        "https://acme.test/about/careers/open-roles/",
        "https://acme.test/company/careers/all",
    ]


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://acme.test/careers", True),
        ("https://acme.test/company/peak-careers/opportunities/", True),
        ("https://acme.test/opportunities-acme/jobs", True),
        ("https://careers.acme.test/", True),
        ("https://acme.test/company/opportunities", True),
        ("https://acme.test/team", False),
        ("https://acme.test/skills/collaborate", False),
        ("https://acme.test/apply/opportunities/opportunity/growth-programme/", False),
        ("https://acme.test/blog/steve-jobs-and-me", False),
    ],
)
def test_addresses_that_are_about_jobs(url: str, expected: bool) -> None:
    assert is_careers_address(url) is expected


def test_addresses() -> None:
    assert web_url(HOME, "javascript:alert(1)") is None
    assert web_url(HOME, " /jobs#x ") == "https://acme.test/jobs"
    assert same_site("https://a.acme.test/x", "acme.test")
    assert not same_site("https://notacme.test/", "acme.test")
    assert not same_site("http://[bad", "acme.test")


@pytest.mark.parametrize(
    ("company", "found", "likeness"),
    [
        ("PolyAI", "Poly AI Ltd", "same"),
        ("Wayve", "Wayve UK Limited", "same"),
        ("Wayve", "Wayve Careers", "same"),
        ("Cohere", "Cohere Health", "similar"),
        ("Scale", "Scale AI", "similar"),
        ("Cleo", "Cleopatra", "similar"),
        ("Oxa", "Oxalis", "different"),
        ("Faculty", "Acme", "different"),
        ("Acme", "", "different"),
        ("Ltd", "UK", "different"),
    ],
)
def test_company_names(company: str, found: str, likeness: str) -> None:
    assert compare(company, found) == compare(found, company) == likeness


@pytest.mark.parametrize(
    ("company", "board", "likeness"),
    [
        ("Luminance", Board("workable", "luminance-1", ""), "same"),
        ("Thought Machine", Board("ashby", "thought-machine", ""), "same"),
        ("V7 Labs", Board("ashby", "v7labs.com", ""), "same"),
        ("incident.io", Board("ashby", "incident", ""), "similar"),
        ("Octopus Energy", Board("lever", "octoenergy", ""), "different"),
        ("Acme", Board("teamtailor", "careers.acme.test", ""), "same"),
        ("Other", Board("teamtailor", "careers.acme.test", ""), "different"),
    ],
)
def test_board_names(company: str, board: Board, likeness: str) -> None:
    assert compare_board_name(company, board) == likeness
