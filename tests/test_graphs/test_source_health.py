"""SPEC-001 FR-8 to FR-10 and FR-12: outcomes, timed retry, alerts, Adzuna switch."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from marketforge.agents.data_collection import source_health as sh

NOW = datetime(2026, 12, 24, 7, tzinfo=UTC)


def http_error(code: int) -> httpx.HTTPStatusError:
    url = "https://api.test/?app_key=SECRET"
    return httpx.HTTPStatusError(
        f"{code} for {url}", request=httpx.Request("GET", url), response=httpx.Response(code)
    )


class TestOutcome:
    @pytest.mark.parametrize(
        "event,expected",
        [
            (lambda: sh.record_error(http_error(401), "x"), "blocked"),
            (lambda: sh.record_error(http_error(429), "x"), "blocked"),
            (lambda: sh.record_error(httpx.ReadTimeout("t"), "x"), "failed"),
            (lambda: sh.record_status(500, "x"), "failed"),
            (lambda: sh.record_status(200, "x"), "empty"),
            (lambda: sh.record_missing_key("K"), "failed"),
        ],
    )
    def test_zero_jobs_are_told_apart(self, event, expected):
        with sh.collect_fetches() as fetches:
            event()
        assert sh.classify(0, fetches).status == expected

    def test_jobs_with_some_failures_is_partial(self):
        with sh.collect_fetches() as fetches:
            sh.record_status(200, "a")
            sh.record_status(404, "b")
        assert sh.classify(5, fetches) == sh.Outcome("partial", "b HTTP 404")

    async def test_agent_that_crashes_is_failed_not_empty(self, monkeypatch):
        from marketforge.agents import base

        class Broken(base.DeepAgent):
            agent_id, department = "broken_v1", "data_collection"

            async def plan(self, context, state):
                sh.record_status(200, "x")
                raise KeyError("boom")

            async def execute(self, plan, state):
                return {}

            async def reflect(self, plan, result, state):
                return {}

            async def output(self, result, reflection):
                return {"jobs": []}

        class Store:
            def load(self, *args):
                return {}

            def save(self, state):
                pass

        monkeypatch.setattr(base, "AgentStateStore", Store)
        with sh.collect_fetches() as fetches:
            await Broken().run({})
        assert sh.classify(0, fetches) == sh.Outcome("failed", "agent stopped: KeyError")

    def test_reason_never_contains_the_url_or_key(self):
        with sh.collect_fetches() as fetches:
            sh.record_error(http_error(403), "adzuna")
        assert "SECRET" not in sh.classify(0, fetches).reason

    async def test_parallel_sources_do_not_mix(self):
        async def source(code):
            with sh.collect_fetches() as fetches:

                async def sub():
                    await asyncio.sleep(0)
                    sh.record_status(code, str(code))

                await asyncio.gather(sub(), sub())
                return sh.classify(0, fetches).status

        assert await asyncio.gather(source(200), source(403)) == ["empty", "blocked"]


class TestRetry:
    def run(self, adaptive, count, now):
        return sh.update_adaptive(adaptive, {"reed": count}, {}, now)[0]

    def test_source_disabled_under_the_old_format_is_active(self):
        old = {"disabled_sources": ["reed"], "source_yields": {"reed": [0, 0, 0]}}
        assert sh.plan_sources(["reed"], old, now=NOW) == (["reed"], {})
        assert "disabled_sources" not in self.run(old, 0, NOW)

    def test_three_zeros_pause_then_retry(self):
        state = {}
        for _ in range(3):
            assert sh.plan_sources(["reed"], state, now=NOW)[0] == ["reed"]
            state = self.run(state, 0, NOW)
        assert sh.plan_sources(["reed"], state, now=NOW + timedelta(days=5))[0] == []
        later = NOW + timedelta(days=7)
        assert sh.plan_sources(["reed"], state, now=later)[0] == ["reed"]
        assert sh.plan_sources(["reed"], self.run(state, 4, later), now=later)[0] == ["reed"]

    def test_input_is_not_changed(self):
        before = {"source_yields": {"reed": [1]}}
        self.run(before, 2, NOW)
        assert before == {"source_yields": {"reed": [1]}}


class TestAlerts:
    def test_sharp_fall_alerts_once(self):
        _, alerts = sh.update_adaptive(
            {"source_yields": {"reed": [50, 48, 52]}}, {"reed": 5}, {}, NOW
        )
        assert alerts == ["reed returned 5 jobs; it usually returns about 50"]

    @pytest.mark.parametrize("history,count", [([50, 48, 52], 40), ([50, 48], 0), ([3, 2, 4], 0)])
    def test_normal_changes_do_not_alert(self, history, count):
        assert sh.sharp_drops({"reed": count}, {"reed": history}) == []


class TestAdzunaSwitch:
    def test_switched_off_is_skipped_and_reported(self):
        active, skipped = sh.plan_sources(["adzuna", "reed"], {}, frozenset({"adzuna"}), NOW)
        assert active == ["reed"]
        assert skipped["adzuna"].status == "off"

    def test_setting_controls_it(self, monkeypatch):
        from marketforge.config.settings import settings

        monkeypatch.setattr(settings.sources, "ai_scraper_enabled", True)
        monkeypatch.setattr(settings.sources, "adzuna_enabled", False)
        assert sh.switched_off_sources() == {"adzuna"}


class TestMissingKeys:
    @pytest.mark.parametrize(
        ("module", "agent", "setting"),
        [
            ("reed_agent", "ReedDeepScoutAgent", "reed_api_key"),
            ("adzuna_agent", "AdzunaDeepScoutAgent", "adzuna_app_id"),
        ],
    )
    async def test_missing_key_is_failed_and_makes_no_request(
        self, monkeypatch, module, agent, setting
    ):
        import importlib

        from marketforge.config.settings import settings

        monkeypatch.setattr(settings.sources, setting, "")
        cls = getattr(
            importlib.import_module(f"marketforge.agents.data_collection.{module}"), agent
        )
        with sh.collect_fetches() as fetches:
            result = await cls().execute(await cls().plan({}, {}), {})
        outcome = sh.classify(len(result["jobs"]), fetches)
        assert outcome.status == "failed"
        assert setting.upper() in outcome.reason
