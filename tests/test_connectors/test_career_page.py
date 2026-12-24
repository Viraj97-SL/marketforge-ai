"""SPEC-001 FR-4: career pages keep a job only when the page gives a UK location."""

from __future__ import annotations

import json

import pytest

from marketforge.connectors.career_page import parse_career_page


def parse(markup):
    return parse_career_page(
        markup, "https://acme.test/careers", company="Acme", source="career_pages", id_prefix="cp"
    )


def ld(*postings):
    return f'<script type="application/ld+json">{json.dumps({"@graph": list(postings)})}</script>'


def posting(city, country, title="ML Engineer"):
    return {
        "@type": "JobPosting",
        "title": title,
        "url": "/jobs/1",
        "jobLocation": {"address": {"addressLocality": city, "addressCountry": country}},
    }


def test_json_ld_keeps_only_uk_jobs_with_their_real_city():
    jobs, strategy = parse(ld(posting("Leeds", "GB"), posting("Boston", "US")))
    assert strategy == "json_ld"
    assert [(j.location, j.url) for j in jobs] == [("Leeds", "https://acme.test/jobs/1")]


@pytest.mark.parametrize(
    "markup,expected",
    [
        ('<li><a href="/j/1"><h3>Machine Learning Engineer</h3><p>London</p></a></li>', ["London"]),
        (
            '<li><a href="/j/1">Data Scientist</a> <span>Manchester, UK</span></li>',
            ["Manchester, UK"],
        ),
        ('<li><a href="/j/1">Machine Learning Engineer</a></li>', []),  # no location given
        ('<li><a href="/j/1">Machine Learning Engineer</a> <b>Paris</b></li>', []),
        ('<nav><a href="/ai">AI Platform</a><a href="/uk">Contact London</a></nav>', []),
        ('<p><a href="/blog/llm">Scaling our LLM stack</a> 6 min reading, London</p>', []),
        ('<li><a href="/j/1">ML Engineer</a> 6 min reading</li>', []),
        ('<li><a href="mailto:x@acme.test">AI Engineer</a> London</li>', []),
    ],
)
def test_links(markup, expected):
    assert [j.location for j in parse(markup)[0]] == expected


def test_broken_json_ld_is_ignored():
    assert parse('<script type="application/ld+json">{oops</script>') == ([], "")


def test_javascript_url_never_reaches_a_job():
    [job], _ = parse(ld({**posting("Leeds", "GB"), "url": "javascript:alert(1)"}))
    assert job.url == "https://acme.test/careers"


def test_job_model_drops_unsafe_urls():
    from marketforge.models.job import RawJob

    job = RawJob(
        job_id="1", title="t", company="c", location="l", source="s", url="JavaScript:alert(1)"
    )
    assert job.url == ""


def test_hostile_markup_does_not_lose_the_other_vacancies():
    deep = '<script type="application/ld+json">' + "[" * 100_000 + "</script>"
    broken_link = '<li><a href="http://[x">AI Engineer</a> London</li>'
    good = '<li><a href="/j/1">Data Scientist</a> London</li>'
    assert [j.title for j in parse(deep + broken_link + good)[0]] == ["Data Scientist"]
