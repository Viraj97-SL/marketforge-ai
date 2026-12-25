"""SPEC-003 FR-1: Recruitee, Teamtailor, Personio and SmartRecruiters replies."""

from __future__ import annotations

from typing import Any

import pytest

from marketforge.connectors.ats import BOARDS, Board, board_url, decode, parse_board
from marketforge.connectors.uk_location import Place, uk_location
from marketforge.models.job import RawJob
from tests.test_connectors.feeds import (
    PS,
    RC,
    SR,
    TT,
    Spec,
    personio,
    personio_feed,
    read,
    recruitee,
    smartrecruiters,
    teamtailor,
)

ALL = [RC, TT, PS, SR]
WITH_COUNTRY = [RC, TT, SR]
every_system = pytest.mark.parametrize("board", ALL, ids=lambda b: b.platform)
every_system_with_country = pytest.mark.parametrize("board", WITH_COUNTRY, ids=lambda b: b.platform)
PREFIX = {"recruitee": "rc", "teamtailor": "tt", "personio": "ps", "smartrecruiters": "sr"}


def only(board: Board, posting: Any) -> RawJob:
    [job] = read(board, posting)
    return job


@every_system
class TestEverySystem:
    def test_fields_come_from_the_source(self, board: Board) -> None:
        job = only(board, Spec())
        assert job.job_id == f"{PREFIX[board.platform]}_1"
        assert (job.title, job.company) == ("Machine Learning Engineer", "Acme AI")
        assert (job.location, job.url) == ("London", "https://jobs.acme.test/1")
        assert str(job.posted_date) == "2026-12-15"
        assert "Build & ship LLMs" in job.description
        assert (job.source, job.found_by) == ("ats_direct", "feed")

    @pytest.mark.parametrize(
        "place", ["Berlin", "London, Ontario", "Cambridge, MA", "Remote (US)", "Remote", ""]
    )
    def test_places_outside_the_uk_are_rejected(self, board: Board, place: str) -> None:
        assert read(board, Spec(places=((place, None),))) == []

    @pytest.mark.parametrize("place", ["London", "Remote, UK", "Leeds, United Kingdom"])
    def test_uk_places_are_kept_as_written(self, board: Board, place: str) -> None:
        assert only(board, Spec(places=((place, None),))).location == place

    def test_other_roles_are_not_kept(self, board: Board) -> None:
        assert read(board, Spec(title="Account Executive, AI")) == []

    def test_escaped_markup_becomes_text(self, board: Board) -> None:
        job = only(board, Spec(html="&lt;b&gt;R&amp;amp;D&lt;/b&gt; team"))
        assert "R&D team" in job.description
        assert "<b>" not in job.description

    def test_link_that_is_not_a_web_address_is_dropped(self, board: Board) -> None:
        assert only(board, Spec(url="javascript:alert(1)")).url == ""

    @pytest.mark.parametrize(
        "text,expected",
        [
            ("<p>Salary £80,000 - £100,000.</p>", (80000, 100000)),
            ("<p>Salary $180,000 - $200,000.</p>", (None, None)),
            ("<p>Salary £4,000 - £5,000 per month.</p>", (None, None)),
        ],
    )
    def test_pay_in_the_text(
        self, board: Board, text: str, expected: tuple[int | None, int | None]
    ) -> None:
        job = only(board, Spec(html=text))
        assert (job.salary_min, job.salary_max) == expected

    def test_one_bad_posting_does_not_lose_the_others(self, board: Board) -> None:
        jobs = read(board, Spec(id="9", title=None), Spec(id="1"))
        assert [j.job_id for j in jobs] == [f"{PREFIX[board.platform]}_1"]

    def test_all_postings_bad_is_an_error(self, board: Board) -> None:
        with pytest.raises(ValueError):
            read(board, Spec(title=None))

    def test_html_instead_of_the_feed_is_an_error(self, board: Board) -> None:
        page = b"<!doctype html><html><body><p>Not found<br></body></html>"
        with pytest.raises(ValueError):
            parse_board(board, decode(board, page))

    def test_empty_feed_has_no_jobs(self, board: Board) -> None:
        assert read(board) == []


@every_system_with_country
class TestCountry:
    def test_country_beats_the_city_name(self, board: Board) -> None:
        assert read(board, Spec(places=(("London", "CA"),))) == []
        assert read(board, Spec(places=(("Cambridge", "United States"),))) == []

    def test_blank_city_with_uk_country(self, board: Board) -> None:
        assert only(board, Spec(places=(("", "GB"),))).location == "UK"

    @pytest.mark.parametrize("payload", [b"[]", b'"x"', b'{"error": 1}', b"null"])
    def test_wrong_top_level_shape_is_an_error(self, board: Board, payload: bytes) -> None:
        with pytest.raises(ValueError):
            parse_board(board, decode(board, payload))


@pytest.mark.parametrize("board", [RC, TT, PS], ids=lambda b: b.platform)
def test_uk_office_among_several_is_the_one_shown(board: Board) -> None:
    places = (("Berlin", None), ("Leeds", None), ("Paris", None))
    assert only(board, Spec(places=places)).location == "Leeds"


class TestRecruitee:
    def pay(self, **over: Any) -> RawJob:
        salary = {"min": 70000, "max": 90000, "period": "year", "currency": "GBP", **over}
        return only(RC, {**recruitee(Spec()), "salary": salary})

    def test_yearly_pay_is_stored_with_its_currency(self) -> None:
        job = self.pay(currency="eur")
        assert (job.salary_min, job.salary_max, job.salary_currency) == (70000, 90000, "EUR")

    def test_pay_given_as_text_is_read(self) -> None:
        assert self.pay(min="70000", max=None).salary_min == 70000

    @pytest.mark.parametrize(
        "over",
        [
            {"period": "month", "min": 5000, "max": 6000},
            {"period": None},
            {"period": "week"},
            {"currency": None},
            {"min": "a lot", "max": "more"},
            {"min": 90000, "max": 70000},
            {"min": 40, "max": 60},
        ],
    )
    def test_unclear_pay_is_ignored_but_the_job_is_kept(self, over: dict[str, Any]) -> None:
        job = self.pay(**over)
        assert (job.salary_min, job.salary_max) == (None, None)

    def test_mailbox_address_is_never_stored(self) -> None:
        assert "recruitee.test" not in only(RC, Spec()).model_dump_json()

    def test_unpublished_offer_is_skipped(self) -> None:
        assert read(RC, {**recruitee(Spec()), "status": "closed"}) == []

    def test_requirements_are_part_of_the_description(self) -> None:
        assert "PyTorch" in only(RC, Spec()).description

    @pytest.mark.parametrize(
        "flags,mode",
        [
            ({"remote": True, "hybrid": False, "on_site": False}, "remote"),
            ({"remote": True, "hybrid": True, "on_site": False}, "hybrid"),
            ({"remote": False, "hybrid": False, "on_site": True}, "onsite"),
            ({"remote": None, "hybrid": None, "on_site": None}, "unknown"),
        ],
    )
    def test_work_model(self, flags: dict[str, Any], mode: str) -> None:
        assert only(RC, {**recruitee(Spec()), **flags}).work_model == mode

    def test_remote_job_abroad_is_not_open_to_the_uk(self) -> None:
        assert read(RC, Spec(places=(("", "FR"),), remote=True)) == []
        assert only(RC, Spec(places=(("", "GB"),), remote=True)).location == "Remote, UK"


class TestTeamtailor:
    def test_item_without_job_data_has_no_place_and_is_skipped(self) -> None:
        item = teamtailor(Spec(id="2"))
        del item["_jobposting"]
        assert [j.job_id for j in read(TT, item, Spec())] == ["tt_1"]

    def test_remote_job_open_to_the_uk(self) -> None:
        item = teamtailor(Spec(places=(("Stockholm", "SE"),)))
        item["_jobposting"]["applicantLocationRequirements"] = {"name": "United Kingdom"}
        item["_jobposting"]["jobLocationType"] = "TELECOMMUTE"
        job = only(TT, item)
        assert (job.location, job.work_model) == ("Remote, UK", "remote")

    def test_region_called_new_south_wales_is_not_the_uk(self) -> None:
        item = teamtailor(Spec(places=(("", "AU"),)))
        address = item["_jobposting"]["jobLocation"][0]["address"]
        address["addressRegion"] = "New South Wales"
        assert read(TT, item) == []

    def test_own_domain(self) -> None:
        assert board_url(TT) == "https://acme.teamtailor.com/jobs.json"
        own = Board("teamtailor", "career.example.com", "Example")
        assert board_url(own) == "https://career.example.com/jobs.json"

    @pytest.mark.parametrize("name", ["127.0.0.1", "10.0.0.1", "example.com.", "a.b/c"])
    def test_addresses_that_are_not_domains_are_refused(self, name: str) -> None:
        with pytest.raises(ValueError):
            Board("teamtailor", name, "X")


class TestPersonio:
    def test_english_descriptions_are_requested(self) -> None:
        assert board_url(PS) == "https://acme.jobs.personio.de/xml?language=en"

    def test_job_without_descriptions_is_kept(self) -> None:
        position = (
            "<position><id>5</id><office>London</office><name>Data Scientist</name>"
            "<jobDescriptions/></position>"
        )
        [job] = parse_board(PS, decode(PS, personio_feed(position)))
        assert (job.job_id, job.description, job.posted_date) == ("ps_5", "", None)
        assert job.url == "https://acme.jobs.personio.de/job/5"

    def test_external_entity_is_refused_and_never_read(self, tmp_path: Any) -> None:
        secret = tmp_path / "secret.txt"
        secret.write_text("TOP-SECRET")
        attack = (
            f'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY e SYSTEM "file://{secret}">]>'
            f"<workzag-jobs>{personio(Spec(html='x')).replace('London', 'London &e;')}"
            "</workzag-jobs>"
        ).encode()
        with pytest.raises(ValueError) as refused:
            decode(PS, attack)
        assert "TOP-SECRET" not in str(refused.value)

    def test_entity_bomb_is_refused(self) -> None:
        bomb = (
            b'<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;">]>'
            b"<workzag-jobs>&b;</workzag-jobs>"
        )
        with pytest.raises(ValueError):
            decode(PS, bomb)

    @pytest.mark.parametrize(
        "content", [b"", b"<other/>", b"<workzag-jobs>", b'{"jobs": []}', b"\xff\xfe\x00"]
    )
    def test_wrong_content_is_an_error(self, content: bytes) -> None:
        with pytest.raises(ValueError):
            decode(PS, content)


class TestSmartRecruiters:
    def test_first_page_url(self) -> None:
        assert board_url(SR) == (
            "https://api.smartrecruiters.com/v1/companies/Acme/postings"
            "?country=gb&limit=100&offset=0"
        )

    def test_company_blurb_is_left_out(self) -> None:
        job = only(SR, Spec())
        assert "PyTorch" in job.description
        assert "raised" not in job.description

    def test_closed_posting_is_skipped(self) -> None:
        posting = smartrecruiters(Spec())
        posting["detail"]["active"] = False
        assert read(SR, posting) == []

    @pytest.mark.parametrize(
        "flags,mode",
        [
            ({"remote": True, "hybrid": False}, "remote"),
            ({"remote": False, "hybrid": True}, "hybrid"),
            ({}, "unknown"),
        ],
    )
    def test_work_model(self, flags: dict[str, bool], mode: str) -> None:
        posting = smartrecruiters(Spec())
        posting["location"] = {"city": "London", "country": "gb", **flags}
        assert only(SR, posting).work_model == mode


@pytest.mark.parametrize("text", ["Sydney, New South Wales", "New England"])
def test_places_named_after_uk_countries_are_not_the_uk(text: str) -> None:
    assert uk_location([Place(text)]) is None


def test_unknown_system_is_refused() -> None:
    with pytest.raises(ValueError):
        Board("workday", "acme", "Acme")  # type: ignore[arg-type]


def test_new_boards_are_listed() -> None:
    listed = {b.name: b for b in BOARDS if b.platform == "smartrecruiters"}
    assert set(listed) == {"Wise", "Version1", "Experian", "Ubisoft2"}
    assert not any(b.is_startup for b in listed.values())
