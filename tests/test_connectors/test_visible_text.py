"""SPEC-005: adverts are stored as the text a reader sees."""

from __future__ import annotations

import json

import pytest

from marketforge.connectors.career_page import parse_career_page
from marketforge.models.job import RawJob
from marketforge.utils.visible_text import remove_invisible, visible_text

HIDDEN = [
    "<!-- secret -->",
    "<script>secret</script>",
    "<style>.secret{}</style>",
    "<template>secret</template>",
    "<noscript>secret</noscript>",
    "<p hidden>secret</p>",
    '<p style="display:none">secret</p>',
    '<p style="color:red; DISPLAY : none !important">secret</p>',
    '<div style="visibility: hidden"><b>secret</b></div>',
    '<span style="opacity:0">secret</span>',
    '<span style="opacity: 0.0">secret</span>',
    '<span style="font-size:0px">secret</span>',
    '<span style="font-size:0">secret</span>',
]
SHOWN = [
    "<p>shown</p>",
    '<p style="opacity:0.9">shown</p>',
    '<p style="opacity:1">shown</p>',
    '<p style="font-size:0.9em">shown</p>',
    '<p style="font-size:10px">shown</p>',
    '<p style="fill-opacity:0">shown</p>',
    '<p style="display:block">shown</p>',
    '<p aria-hidden="true">shown</p>',
    "<p style>shown</p>",
]


@pytest.mark.parametrize("markup", HIDDEN)
def test_hidden_text_is_left_out(markup: str) -> None:
    assert visible_text(f"<p>Before</p>{markup}<p>after</p>") == "Before after"


@pytest.mark.parametrize("markup", SHOWN)
def test_other_text_is_kept(markup: str) -> None:
    assert visible_text(markup) == "shown"


def test_conversion_is_otherwise_unchanged() -> None:
    assert visible_text("<p>R&amp;D</p>\n<ul><li>Python</li><li>C++</li></ul>") == (
        "R&D \n Python C++"
    )
    assert visible_text("&lt;p&gt;Pay &amp;amp; perks&lt;/p&gt;") == "Pay & perks"  # escaped twice
    assert visible_text("under < £50k, over > 3 years") == "under < £50k, over > 3 years"
    assert visible_text("") == ""


def test_hidden_text_is_found_when_the_feed_escapes_its_html() -> None:
    assert visible_text("&lt;p hidden&gt;secret&lt;/p&gt;&lt;b&gt;ok&lt;/b&gt;") == "ok"


def test_deeply_nested_markup() -> None:
    assert visible_text("<div>" * 5_000 + "ok") == "ok"


@pytest.mark.parametrize(
    "char",
    ["\u200b", "\u200d", "\u202e", "\u2066", "\ufeff", "\u00ad", "\ufe0f", "\u3164", "\x00"]
    + ["\U000e0041", "\U000e0100", "\U000e0002", "\u2800"],
)
def test_invisible_characters_are_removed(char: str) -> None:
    assert remove_invisible(f"a{char}b") == "ab"


def test_visible_characters_are_kept() -> None:
    text = "Café – £50k–£60k\n\tZoë 東京 🚀 “quoted”\xa0end"
    assert remove_invisible(text) == text
    assert remove_invisible("plain") == "plain"


def test_every_source_is_cleaned_when_the_job_is_built() -> None:
    job = RawJob(
        job_id="1",
        title="ML\u200b Engineer",
        company="Ac\u2066me",
        location="Lon\u00addon",
        description="Python\U000e0041",
        url="https://x.test",
        source="reed",
    )
    assert (job.title, job.company, job.location) == ("ML Engineer", "Acme", "London")
    assert job.description == "Python"


def test_career_pages_leave_out_hidden_text() -> None:
    posting = {
        "@type": "JobPosting",
        "title": "Data Scientist",
        "jobLocation": {"address": {"addressLocality": "London", "addressCountry": "GB"}},
        "description": "<p>Use Python</p><p style='display:none'>secret</p>",
    }
    link = (
        '<li><a href="/jobs/1"><i hidden>secret</i>ML Engineer</a> London'
        '<span style="display:none">secret</span></li>'
    )
    for page, expected in (
        (f'<script type="application/ld+json">{json.dumps(posting)}</script>', "Use Python"),
        (link, "ML Engineer London"),
    ):
        [[job], _] = parse_career_page(
            page, "https://acme.test/careers", company="Acme", source="t", id_prefix="t"
        )
        assert job.description == expected
        assert "secret" not in job.title


def test_board_cards_leave_out_hidden_text() -> None:
    from marketforge.agents.data_collection import specialist_boards_agent as boards

    card = (
        '<article class="job"><h2>ML <i hidden>secret</i>Engineer</h2><a href="/1">x</a>'
        '<p class="desc">Use Python<span style="opacity:0">secret</span></p></article>'
    )
    agent = boards.SpecialistBoardsDeepAgent()
    [job] = agent._parse_board(card, "https://board.test/", "b")
    assert (job.title, job.description) == ("MLEngineer", "Use Python")


def test_api_feeds_are_converted_to_text() -> None:
    from marketforge.agents.data_collection.adzuna_agent import AdzunaConnector
    from marketforge.agents.data_collection.reed_agent import ReedConnector

    markup = "<strong>Python</strong><!-- secret -->"
    reed = {"jobId": 1, "jobTitle": "ML Engineer", "jobDescription": markup}
    adzuna = {"id": 1, "title": "ML Engineer", "description": markup}
    assert ReedConnector()._parse(reed).description == "Python"
    assert AdzunaConnector()._parse(adzuna).description == "Python"
