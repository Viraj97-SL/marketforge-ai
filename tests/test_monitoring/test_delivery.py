"""SPEC-006 FR-8 and FR-9: no repeats within a day, and one "recovered" message."""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from marketforge.monitoring import telegram
from marketforge.monitoring.delivery import News, deliver, render
from marketforge.monitoring.findings import CRITICAL, INFO, WARNING, Assessment, Finding
from marketforge.monitoring.telegram import text_length
from tests.test_monitoring.conftest import NOW, Database

HOUR = timedelta(hours=1)
REED = Finding("source:reed", WARNING, "Reed failed.")


def give(
    *findings: Finding, at: datetime = NOW, judged: frozenset[str] = frozenset({"source"})
) -> bool:
    return deliver(Assessment(findings, judged), at)


@pytest.mark.usefixtures("db")
class TestDedupe:
    def test_same_finding_is_sent_once_a_day(self, sent: list[str]) -> None:
        assert give(REED)
        assert give(REED, at=NOW + 23 * HOUR)
        assert len(sent) == 1
        assert give(REED, at=NOW + 24 * HOUR)
        assert len(sent) == 2

    def test_recovered_is_sent_once(self, sent: list[str]) -> None:
        give(REED)
        give(REED, at=NOW + 25 * HOUR)
        give(at=NOW + 26 * HOUR)
        give(at=NOW + 27 * HOUR)
        assert len(sent) == 3
        assert "Recovered: Reed failed." in sent[-1]
        assert sent[-1].count("Recovered") == 1

    def test_a_problem_that_comes_back_is_news(self, sent: list[str]) -> None:
        give(REED)
        give(at=NOW + HOUR)
        give(REED, at=NOW + 2 * HOUR)
        assert len(sent) == 3

    def test_similar_keys_are_kept_apart(self, sent: list[str]) -> None:
        longer = Finding("source:reed_uk", WARNING, "Other failed.")
        give(REED, longer)
        give(longer, at=NOW + HOUR)
        give(at=NOW + 2 * HOUR)
        assert "Reed failed" in sent[1] and "Other" not in sent[1]
        assert "Other failed" in sent[2] and "Reed" not in sent[2]

    def test_a_check_that_did_not_run_has_not_recovered(self, sent: list[str]) -> None:
        give(REED)
        give(at=NOW + HOUR, judged=frozenset())
        assert len(sent) == 1

    def test_events_never_recover(self, sent: list[str]) -> None:
        event = Finding("log:x", INFO, "Logged.", recovers=False)
        give(event)
        give(event, at=NOW + HOUR)
        give(at=NOW + HOUR, judged=frozenset({"log"}))
        assert len(sent) == 1
        give(event, at=NOW + 48 * HOUR)
        assert len(sent) == 2

    def test_a_stuck_run_is_reported_only_once(self, sent: list[str]) -> None:
        stuck = Finding("stuck:r1", CRITICAL, "Stuck.", recovers=False, repeats=False)
        give(stuck)
        give(stuck, at=NOW + 120 * HOUR)
        assert len(sent) == 1


def test_undelivered_findings_are_tried_again(
    db: Database, sent: list[str], monkeypatch: pytest.MonkeyPatch
) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(telegram, "send_message", lambda message: False)
        assert not give(REED)
    assert db.rows("alert_log") == []
    assert give(REED, at=NOW + HOUR)
    assert len(sent) == 1


def test_rows_from_other_departments_are_left_alone(db: Database, sent: list[str]) -> None:
    db.insert(
        "alert_log", alert_id="abc", severity=2, department="data_collection", message="reed fell"
    )
    give()
    assert sent == []
    assert db.rows("alert_log", "acknowledged_at") == [{"acknowledged_at": None}]


@pytest.mark.usefixtures("broken_db")
def test_database_down_still_sends(sent: list[str]) -> None:
    assert give(REED)
    assert "Reed failed." in sent[0]


def test_worst_first_and_what_does_not_fit_is_counted() -> None:
    many = [Finding(f"log:{n}", INFO, f"{n} " + "\N{LARGE RED CIRCLE}" * 400) for n in range(50)]
    digest = render("Head", News(many, [], known=2))
    assert text_length(digest.text) <= 4_096
    assert 0 < len(digest.fresh) < 50
    assert f"{50 - len(digest.fresh)} more did not fit" in digest.text
    assert "last message: 2." in digest.text


def test_only_what_was_shown_counts_as_sent(db: Database, sent: list[str]) -> None:
    many = [Finding(f"source:{n}", INFO, f"{n} " + "y" * 590) for n in range(20)]
    give(*many, REED)
    assert sent[0].index("Reed failed.") < sent[0].index("0 yyy")
    shown = len(db.rows("alert_log"))
    assert 0 < shown < 21


def test_messages_are_redacted_and_markup_is_left_as_text(db: Database, sent: list[str]) -> None:
    hostile = "*<b>Job</b>* [x](y) https://a.test/?key=AIzaLEAK"
    give(Finding("source:x", WARNING, hostile))
    assert "*<b>Job</b>* [x](y)" in sent[0]
    assert "AIzaLEAK" not in sent[0]
