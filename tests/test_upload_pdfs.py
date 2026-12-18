"""PDFs are read in a separate process with hard limits (ADR-033, ADR-028 row 20).

The hostile PDFs are real: :mod:`tests.pdf_samples` writes them byte by byte. Where a test
lowers a limit, it is only to keep the test fast; the defaults are checked separately.
"""

from __future__ import annotations

import io
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from ihub.auth.errors import RateLimitedError
from ihub.auth.models import Principal
from ihub.auth.rbac import Role
from ihub.reporting import pdf_sandbox
from ihub.reporting.models import Assignment, Unit, UnitRole
from ihub.reporting.pdf_details import PdfUnreadableError, extract
from ihub.reporting.pdf_sandbox import (
    TOO_HARD,
    UNREADABLE_EXIT,
    PdfBusyError,
    SandboxedPdfExtractor,
    SandboxLimits,
)
from ihub.reporting.service import ReportingService
from tests import store_backends
from tests.pdf_samples import page_tree_bomb, text_flood
from tests.test_reporting_pdf import XMP_ARTICLE, make_pdf

MIB = 1024 * 1024


def test_the_defaults_are_the_adr_limits() -> None:
    limits = SandboxLimits()
    assert limits.memory_bytes == 512 * MIB
    assert limits.cpu_seconds == 10
    assert limits.wall_seconds == 15


def test_an_ordinary_pdf_reads_the_same_in_the_sandbox() -> None:
    data = make_pdf(["https://doi.org/10.1000/xyz123"], title="Soil and water", xmp=XMP_ARTICLE)
    assert SandboxedPdfExtractor()(data) == extract(data)


@pytest.mark.parametrize(
    ("data", "message"),
    [(b"not a pdf", "not a PDF"), (b"", "empty"), (b"%PDF-1.7\nnonsense", "could not be read")],
)
def test_the_childs_own_refusals_reach_staff(data: bytes, message: str) -> None:
    with pytest.raises(PdfUnreadableError, match=message):
        SandboxedPdfExtractor()(data)


def test_a_file_over_the_size_limit_is_refused_before_a_process_starts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(subprocess, "Popen", None)  # would fail if called
    with pytest.raises(PdfUnreadableError, match="20 MB"):
        SandboxedPdfExtractor()(b"%PDF-" + b"\x00" * (20 * MIB))


def test_a_pdf_that_never_ends_is_stopped_by_the_cpu_limit() -> None:
    data = text_flood(50, compressed=True)  # about a minute of CPU in the API
    started = time.perf_counter()
    with pytest.raises(PdfUnreadableError, match="Enter the details by hand"):
        SandboxedPdfExtractor(SandboxLimits(cpu_seconds=1, wall_seconds=30))(data)
    assert time.perf_counter() - started < 10


def test_a_pdf_that_never_ends_is_stopped_by_the_clock() -> None:
    # Blocked on nothing the CPU limit sees? The wall-clock limit still ends it.
    data = text_flood(50, compressed=True)
    started = time.perf_counter()
    with pytest.raises(PdfUnreadableError, match="Enter the details by hand"):
        SandboxedPdfExtractor(SandboxLimits(cpu_seconds=60, wall_seconds=1))(data)
    assert time.perf_counter() - started < 5


MEASURE = """
import resource, sys
from ihub.reporting.pdf_details import PdfUnreadableError
from ihub.reporting.pdf_sandbox import SandboxedPdfExtractor, SandboxLimits
limits = SandboxLimits(memory_bytes=int(sys.argv[1]), wall_seconds=60)
data = sys.stdin.buffer.read()
before = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
try:
    SandboxedPdfExtractor(limits)(data)
    print("read")
except PdfUnreadableError:
    print("refused")
print(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss - before)
print(resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss)
"""


def test_a_pdf_that_eats_memory_cannot_take_more_than_its_limit() -> None:
    # Measured from a fresh process, whose only child is the sandbox that read this PDF.
    limit = 200 * MIB
    data = text_flood(50, compressed=True)  # gigabytes, read in the API
    measured = subprocess.run(  # noqa: S603 - this interpreter and the code above
        [sys.executable, "-c", MEASURE, str(limit)],
        input=data,
        capture_output=True,
        check=True,
        timeout=120,
    )
    outcome, grown_kib, child_kib = measured.stdout.decode().split()
    assert outcome in {"read", "refused"}  # read in part when the parser ran out, or refused
    assert int(child_kib) * 1024 <= limit
    assert int(grown_kib) * 1024 < 20 * MIB  # the process standing in for the API did not grow


def test_a_page_tree_that_repeats_itself_is_refused() -> None:
    with pytest.raises(PdfUnreadableError):
        SandboxedPdfExtractor()(page_tree_bomb(fanout=20, depth=8))


def test_the_child_inherits_no_settings_and_runs_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seen: dict[str, Any] = {}

    class Recorder:
        returncode = UNREADABLE_EXIT

        def __init__(self, command: list[str], **options: Any) -> None:
            seen.update(options, command=command)

        def communicate(self, data: bytes, timeout: float) -> tuple[bytes, None]:
            return b'{"error": "That file is not a PDF."}', None

    monkeypatch.setenv("IHUB_AUTH_SECRET", "must-not-reach-the-child")
    monkeypatch.setattr(subprocess, "Popen", Recorder)
    with pytest.raises(PdfUnreadableError, match="not a PDF"):
        SandboxedPdfExtractor()(b"x")
    assert seen["env"] == {}
    assert seen["close_fds"] is True
    assert seen["command"][1:5] == ["-I", "-B", "-m", "ihub.reporting.pdf_sandbox"]


def test_one_pdf_at_a_time_per_worker() -> None:
    sandbox = SandboxedPdfExtractor(wait_seconds=0.05)
    sandbox._slots.acquire()  # another request is reading a PDF
    try:
        with pytest.raises(PdfBusyError):
            sandbox(make_pdf(["text"]))
    finally:
        sandbox._slots.release()
    assert sandbox(make_pdf(["text"])).pages == 1


@pytest.mark.parametrize(
    ("returncode", "output", "message"),
    [
        (-9, b"", TOO_HARD),  # killed
        (1, b"Traceback", TOO_HARD),  # crashed
        (0, b"not json", TOO_HARD),
        (0, b'{"pages": 1}', TOO_HARD),
        (UNREADABLE_EXIT, b"garbled", TOO_HARD),
        (UNREADABLE_EXIT, b'{"error": "The file is empty."}', "The file is empty."),
    ],
)
def test_anything_but_a_clean_answer_is_unreadable(
    returncode: int, output: bytes, message: str
) -> None:
    with pytest.raises(PdfUnreadableError) as refused:
        pdf_sandbox._answer(returncode, output)
    assert str(refused.value) == message


# The child's side, run in this process with its limits recorded rather than applied ------------


def test_the_child_sets_every_limit_before_reading(monkeypatch: pytest.MonkeyPatch) -> None:
    applied: list[tuple[int, tuple[int, int]]] = []
    monkeypatch.setattr(resource, "setrlimit", lambda kind, value: applied.append((kind, value)))
    pdf_sandbox._limit(512 * MIB, 10, 64)
    assert dict(applied) == {
        resource.RLIMIT_AS: (512 * MIB, 512 * MIB),
        resource.RLIMIT_CPU: (10, 10),
        resource.RLIMIT_NOFILE: (64, 64),
        resource.RLIMIT_FSIZE: (0, 0),
        resource.RLIMIT_CORE: (0, 0),
        resource.RLIMIT_NPROC: (0, 0),
    }


def run_child(monkeypatch: pytest.MonkeyPatch, data: bytes) -> tuple[int, bytes]:
    limits: list[tuple[int, int, int]] = []
    monkeypatch.setattr(pdf_sandbox, "_limit", lambda *args: limits.append(args))
    out = io.BytesIO()
    monkeypatch.setattr("sys.stdin", SimpleNamespace(buffer=io.BytesIO(data)))
    monkeypatch.setattr("sys.stdout", SimpleNamespace(buffer=out))
    code = pdf_sandbox.main(SandboxLimits().as_args())
    assert limits == [(512 * MIB, 10, 64)]
    return code, out.getvalue()


def test_the_child_answers_with_json(monkeypatch: pytest.MonkeyPatch) -> None:
    data = make_pdf(xmp=XMP_ARTICLE)
    code, output = run_child(monkeypatch, data)
    assert code == 0
    assert pdf_sandbox._answer(code, output) == extract(data)
    code, output = run_child(monkeypatch, b"not a pdf")
    assert code == UNREADABLE_EXIT
    assert b"not a PDF" in output


# The service ------------------------------------------------------------------------------------

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")


def test_the_service_reads_in_the_sandbox_by_default_and_says_when_busy(tmp_path: Path) -> None:
    admin = Principal(user_id="admin", email="admin@unza.ac.zm", role=Role.ADMIN)
    author = Principal(user_id="author", email="author@unza.ac.zm", role=Role.MEMBER)
    service = ReportingService(
        store_backends.reporting_store(tmp_path), lambda: [SCHOOL, CHEM], lambda _: True
    )
    service.assign(admin, Assignment(author.user_id, CHEM.unit_id, UnitRole.CONTRIBUTOR))
    assert isinstance(service._read_pdf, SandboxedPdfExtractor)

    gate = threading.Event()

    def busy(data: bytes) -> Any:
        gate.set()
        raise PdfBusyError

    service._read_pdf = busy
    with pytest.raises(RateLimitedError) as refused:
        service.pdf_details(author, make_pdf(["text"]))
    assert gate.is_set()
    assert refused.value.headers == {"Retry-After": "30"}
