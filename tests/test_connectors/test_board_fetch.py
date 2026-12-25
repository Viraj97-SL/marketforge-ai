"""SPEC-003 FR-1 and FR-6: requests, paging and what is reported for each board."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import httpx
import pytest

from marketforge.agents.data_collection import additional_agents as agents
from marketforge.agents.data_collection import board_fetch
from marketforge.agents.data_collection.source_health import Fetch, classify, collect_fetches
from marketforge.connectors.ats import Board
from marketforge.models.job import RawJob
from tests.test_connectors.feeds import PS, RC, SR, TT, Spec, body, smartrecruiters, sr_detail

Handler = Callable[[httpx.Request], httpx.Response]


async def fetch(handler: Handler, board: Board = SR) -> tuple[list[RawJob] | None, list[Fetch]]:
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with collect_fetches() as log:
            return await board_fetch.fetch_board(client, board), log


def listing(**over: Any) -> dict[str, Any]:
    posting = smartrecruiters(Spec(**{"places": (("London", "gb"),), **over}))
    del posting["detail"]
    return posting


class SmartRecruitersApi:
    """A small stand-in for the list and detail endpoints."""

    def __init__(
        self, postings: list[Any], details: dict[str, httpx.Response] | None = None
    ) -> None:
        self.postings = postings
        self.details = details or {}
        self.offsets: list[int] = []
        self.asked: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        *_, last = request.url.path.split("/")
        if last != "postings":
            self.asked.append(last)
            return self.details.get(last) or httpx.Response(200, json=sr_detail(Spec(id=last)))
        offset = int(request.url.params["offset"])
        assert request.url.params["country"] == "gb"
        self.offsets.append(offset)
        page = self.postings[offset : offset + 100]
        return httpx.Response(200, json={"totalFound": len(self.postings), "content": page})


async def test_details_are_fetched_only_for_ai_titles_in_the_uk() -> None:
    api = SmartRecruitersApi(
        [
            listing(id="1"),
            listing(id="2", title="Office Manager"),
            listing(id="3", places=(("London", "ca"),)),
        ]
    )
    jobs, log = await fetch(api)
    assert api.asked == ["1"]
    assert [j.job_id for j in jobs or []] == ["sr_1"]
    assert [f.result for f in log] == ["ok", "ok"]  # the list and one detail


async def test_every_page_is_read_and_a_repeated_posting_is_fetched_once() -> None:
    postings = [listing(id=str(n), title="Office Manager") for n in range(150)]
    postings[10] = postings[120] = listing(id="ml")
    api = SmartRecruitersApi(postings)
    jobs, _ = await fetch(api)
    assert (api.offsets, api.asked) == ([0, 100], ["ml"])
    assert len(jobs or []) == 1


async def test_zero_jobs_is_reported_as_not_confirmed() -> None:
    jobs, log = await fetch(SmartRecruitersApi([]))
    assert jobs == []
    outcome = classify(0, log)
    assert outcome.status != "empty"
    assert "smartrecruiters:Acme" in outcome.reason
    assert "not confirmed" in outcome.reason


async def test_page_and_detail_limits_are_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(board_fetch, "MAX_PAGES", 2)
    monkeypatch.setattr(board_fetch, "MAX_DETAILS", 3)
    api = SmartRecruitersApi([listing(id=str(n)) for n in range(250)])
    jobs, log = await fetch(api)
    assert (api.offsets, len(api.asked), len(jobs or [])) == ([0, 100], 3, 3)
    reason = classify(3, log).reason
    assert "200 of 250 postings" in reason
    assert "3 of 200 AI jobs" in reason


async def test_one_failed_detail_keeps_the_others() -> None:
    details = {"1": httpx.Response(500), "2": httpx.Response(200, text="<html>")}
    api = SmartRecruitersApi([listing(id=n) for n in "123"], details)
    jobs, log = await fetch(api)
    assert [j.job_id for j in jobs or []] == ["sr_3"]
    assert classify(1, log).status == "partial"


async def test_all_details_failing_means_the_board_was_not_read() -> None:
    api = SmartRecruitersApi([listing(id="1")], {"1": httpx.Response(500)})
    assert (await fetch(api))[0] is None


async def test_no_more_requests_after_being_told_to_slow_down() -> None:
    api = SmartRecruitersApi([listing(id=n) for n in "123"], {"2": httpx.Response(429)})
    jobs, _ = await fetch(api)
    assert api.asked == ["1", "2"]
    assert [j.job_id for j in jobs or []] == ["sr_1"]


async def test_failed_second_page_keeps_the_first() -> None:
    api = SmartRecruitersApi([listing(id=str(n), title="Cook") for n in range(150)])
    api.postings[0] = listing(id="ml")

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(503) if "offset=100" in str(request.url) else api(request)

    jobs, log = await fetch(handler)
    assert len(jobs or []) == 1
    assert "HTTP 503" in classify(1, log).reason


async def test_posting_id_cannot_change_the_request_path() -> None:
    api = SmartRecruitersApi([listing(id="../../admin"), listing(id="1"), "text"])
    await fetch(api)
    assert api.asked == ["1"]


@pytest.mark.parametrize("reply", [{"content": []}, {"totalFound": 1}, [], {"totalFound": "x"}])
async def test_changed_list_shape_is_a_failure(reply: Any) -> None:
    jobs, log = await fetch(lambda _: httpx.Response(200, json=reply))
    assert jobs is None
    assert classify(0, log).status == "failed"


async def test_a_redirect_is_reported_as_a_failure() -> None:
    """A board that moved answers 301, which used to be recorded as a good request."""
    moved = httpx.Response(301, headers={"location": "https://career.acme.test/jobs.json"})
    jobs, log = await fetch(lambda _: moved, TT)
    assert jobs is None
    assert classify(0, log) == ("failed", "teamtailor:acme HTTP 301")


async def test_failing_boards_never_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        host = request.url.host
        if "personio" in host:
            return httpx.Response(404, text="<html><p>Not found</html>")
        if "teamtailor" in host:
            raise RuntimeError("unexpected")
        if "smartrecruiters" in host:
            return httpx.Response(200, text="<html>")
        return httpx.Response(200, content=body(RC, Spec()))

    monkeypatch.setattr(agents, "BOARDS", (PS, TT, SR, RC))
    monkeypatch.setattr(agents, "_ATS_TRANSPORT", httpx.MockTransport(handler))
    agent = agents.ATSDirectDeepAgent()
    with collect_fetches() as log:
        result = await agent.execute(await agent.plan({}, {}), {})
    assert "rc_1" in {j.job_id for j in result["jobs"]}
    reason = classify(1, log).reason
    for board in (PS, TT, SR):
        assert board.key in reason
        assert board.key not in result["yield_map"]
