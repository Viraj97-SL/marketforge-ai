"""SPEC-005: a CV is read in its own process, with limits on time, memory and pages."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import time
import zipfile
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfWriter

import api.main as main
from marketforge.config.settings import settings
from marketforge.cv import parse_worker, sandbox
from marketforge.cv.parser import parse_cv
from tests.test_cv.test_cv_api import _make_docx, _make_pdf

linux_only = pytest.mark.skipif(sys.platform != "linux", reason="memory limits are Linux only")


def pdf_with_pages(count: int) -> bytes:
    writer = PdfWriter()
    for _ in range(count):
        writer.add_blank_page(width=600, height=800)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def docx_with_page_count(pages: int) -> bytes:
    buffer = io.BytesIO(_make_docx(["Experience", "ML Engineer"]))
    with zipfile.ZipFile(buffer, "a") as archive:
        archive.writestr("docProps/app.xml", f"<Properties><Pages>{pages}</Pages></Properties>")
    return buffer.getvalue()


def run_instead(monkeypatch: pytest.MonkeyPatch, code: str) -> None:
    monkeypatch.setattr(sandbox, "_command", lambda _type: [sys.executable, "-c", code])


# ── The process ───────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("data", "file_type"), [(_make_pdf(), "pdf"), (_make_docx(["Skills", "Python"]), "docx")]
)
def test_result_is_the_same_as_in_this_process(data: bytes, file_type: str) -> None:
    result = sandbox.parse_cv_isolated(data, file_type)
    assert result == parse_cv(data, file_type)
    assert result.error is None


def test_a_slow_file_is_stopped_and_the_next_one_works(monkeypatch: pytest.MonkeyPatch) -> None:
    with monkeypatch.context() as patch:
        patch.setattr(settings.api, "cv_parse_timeout_s", 0.5)
        run_instead(patch, "import time; time.sleep(60)")
        start = time.monotonic()
        assert sandbox.parse_cv_isolated(b"", "pdf").error == "timeout"
        assert time.monotonic() - start < 10
    assert sandbox.parse_cv_isolated(_make_pdf(), "pdf").error is None


@linux_only
def test_a_file_that_needs_too_much_memory_is_stopped(monkeypatch: pytest.MonkeyPatch) -> None:
    code = (
        "from marketforge.cv.parse_worker import limit_resources;"
        'limit_resources(256, 10); bytearray({} * 1024 * 1024); print(\'{{"raw_text": "ok"}}\')'
    )
    run_instead(monkeypatch, code.format(400))
    assert sandbox.parse_cv_isolated(b"", "pdf").error == "crashed"
    run_instead(monkeypatch, code.format(10))
    assert sandbox.parse_cv_isolated(b"", "pdf").raw_text == "ok"


@pytest.mark.parametrize("output", ["", "not json", "[]", '{"unknown": 1}', "{}"])
def test_a_broken_result_is_an_error(monkeypatch: pytest.MonkeyPatch, output: str) -> None:
    run_instead(monkeypatch, f"print({output!r})")
    assert sandbox.parse_cv_isolated(b"", "pdf").error == "no_result"


def test_waiting_too_long_for_other_uploads(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings.api, "cv_parse_timeout_s", 0.01)
    assert sandbox._slot.acquire(timeout=1)
    try:
        assert sandbox.parse_cv_isolated(b"", "pdf").error == "busy"
    finally:
        sandbox._slot.release()


def test_the_process_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_API_KEY", "key-of-the-api")
    assert "key-of-the-api" not in str(sandbox._environment())


def test_the_process_loads_no_heavy_modules() -> None:
    code = (
        "import sys, marketforge.cv.parse_worker, pdfplumber, pypdf, docx;"
        "print([m for m in ('torch', 'numpy', 'pandas', 'spacy', 'sklearn', 'sqlalchemy',"
        " 'marketforge.config.settings') if m in sys.modules])"
    )
    done = subprocess.run(
        [sys.executable, "-P", "-c", code],
        env=sandbox._environment(),
        capture_output=True,
        text=True,
        check=True,
    )
    assert done.stdout.strip() == "[]"


# ── The worker, inside this process ───────────────────────────────────────────


def test_worker_writes_only_the_result(monkeypatch: pytest.MonkeyPatch) -> None:
    class Pipe:
        def __init__(self, data: bytes = b"") -> None:
            self.buffer = io.BytesIO(data)

    def noisy(_data: bytes, _type: str, max_pages: int) -> Any:
        print("a library warning")
        return parse_worker.ParsedCV(raw_text=str(max_pages))

    out = Pipe()
    monkeypatch.setattr(parse_worker, "limit_resources", lambda *_a: None)
    monkeypatch.setattr(parse_worker, "silence_logs", lambda: None)
    monkeypatch.setattr(parse_worker, "parse_cv", noisy)
    monkeypatch.setattr(sys, "stdin", Pipe(b"file"))
    monkeypatch.setattr(sys, "stdout", out)
    parse_worker.main(["pdf", "20", "512", "15"])
    assert json.loads(out.buffer.getvalue())["raw_text"] == "20"


def test_worker_reports_running_out_of_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_args: Any, **_kwargs: Any) -> None:
        raise MemoryError

    monkeypatch.setattr(parse_worker, "parse_cv", fail)
    assert json.loads(parse_worker.parse_to_json(b"", "pdf", 1))["error"] == "out_of_memory"


def test_no_resource_limits_on_windows(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setitem(sys.modules, "resource", None)  # importing it would fail
    parse_worker.limit_resources(512, 15)


@linux_only
def test_a_refused_limit_does_not_stop_the_others(monkeypatch: pytest.MonkeyPatch) -> None:
    import resource

    tried: list[int] = []

    def refuse(kind: int, _value: tuple[int, int]) -> None:
        tried.append(kind)
        raise ValueError

    monkeypatch.setattr(resource, "setrlimit", refuse)
    parse_worker.limit_resources(512, 15)
    assert tried == [resource.RLIMIT_AS, resource.RLIMIT_CPU, resource.RLIMIT_CORE]


# ── Length ────────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    ("data", "file_type", "error"),
    [
        (pdf_with_pages(20), "pdf", None),
        (pdf_with_pages(21), "pdf", "too_many_pages"),
        (docx_with_page_count(20), "docx", None),
        (docx_with_page_count(21), "docx", "too_many_pages"),
        (_make_docx(["word " * 19_000]), "docx", None),
        (_make_docx(["word " * 21_000]), "docx", "too_much_text"),
    ],
)
def test_long_files_are_refused(data: bytes, file_type: str, error: str | None) -> None:
    assert parse_cv(data, file_type).error == error


def test_the_second_pdf_reader_has_the_same_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    import pdfplumber

    def fail(*_args: Any) -> None:
        raise ValueError

    monkeypatch.setattr(pdfplumber, "open", fail)
    assert parse_cv(pdf_with_pages(21), "pdf").error == "too_many_pages"
    assert parse_cv(pdf_with_pages(2), "pdf").page_count == 2


# ── Through the API ───────────────────────────────────────────────────────────


def test_a_refused_file_does_not_affect_the_next_upload(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(main.limiter, "is_allowed", lambda *_a, **_k: True)
    monkeypatch.setattr(main, "_compute_market_match", lambda *_a: (0.0, {}, 0))
    client = TestClient(main.app)

    def upload(data: bytes, file_name: str) -> Any:
        return client.post(
            "/api/v1/career/cv-analyse?consent=true", files={"cv_file": (file_name, data)}
        )

    long = upload(pdf_with_pages(21), "cv.pdf")
    assert (long.status_code, long.json()["code"]) == (422, "cv_too_long")
    # 40 MB of text in a small file: within the file scan's limits, not within these
    packed = upload(_make_docx(["word " * 8_000_000]), "cv.docx")
    assert packed.status_code == 422
    good = upload(_make_pdf(), "cv.pdf")
    assert good.status_code == 200, good.text
    assert good.headers["cache-control"] == "no-store"
