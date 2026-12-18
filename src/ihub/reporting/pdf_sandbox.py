"""Read PDFs in a separate process with hard limits, so a hostile file cannot hurt the API.

A PDF is a program-like format: a file of a few kilobytes can describe streams that expand
without end, loops of references or millions of objects. The parser (pypdf) is careful, but a
file made to find a gap in it would otherwise run inside the API process, with its memory, its
time and its secrets. Here each PDF is read by a fresh Python process (ADR-033) that:

- gets the file on its standard input and gives the details back as JSON on its output;
- may use at most 512 MB of memory and 10 s of CPU time, may not write files, dump core or
  start processes, and is killed if it takes longer than 15 s in all;
- inherits no environment, so none of the API's settings or secrets;
- runs one at a time in each API worker, so two workers never hold more than 1 GB for PDFs.

A PDF that breaks a limit gives the same answer as any unreadable PDF: enter the details by hand.

Design: :class:`SandboxedPdfExtractor` is a Proxy for :func:`ihub.reporting.pdf_details.extract`.
It has the same call signature (:class:`PdfReading`), so the reporting service does not know
whether a PDF is read in-process (tests that need speed) or in the sandbox (the default).
"""

from __future__ import annotations

import json
import logging
import resource
import subprocess
import sys
import threading
from dataclasses import asdict, dataclass
from typing import Any, Final, Protocol

from ihub.reporting.pdf_details import (
    MAX_PDF_BYTES,
    PdfDetails,
    PdfUnreadableError,
    Proposal,
    extract,
)

log = logging.getLogger(__name__)

#: The child's exit status for a PDF it read but could not use (the message is on its output).
UNREADABLE_EXIT: Final = 3
TOO_HARD: Final = "The PDF could not be read. Enter the details by hand."
_MIB: Final = 1024 * 1024


class PdfReading(Protocol):
    """Anything that reads a PDF's details the way :func:`pdf_details.extract` does."""

    def __call__(self, data: bytes, /) -> PdfDetails:
        """The details of the PDF in ``data``; :class:`PdfUnreadableError` if there are none."""
        ...


class PdfBusyError(RuntimeError):
    """Every sandbox slot of this worker stayed busy for the whole wait."""


@dataclass(frozen=True)
class SandboxLimits:
    """What one PDF may cost. The defaults are ADR-033's."""

    memory_bytes: int = 512 * _MIB
    cpu_seconds: int = 10
    wall_seconds: float = 15.0
    open_files: int = 64

    def as_args(self) -> list[str]:
        """The limits as the child's command-line arguments."""
        return [str(self.memory_bytes), str(self.cpu_seconds), str(self.open_files)]


class SandboxedPdfExtractor:
    """Reads each PDF in a fresh, limited child process (a Proxy for ``extract``)."""

    def __init__(
        self,
        limits: SandboxLimits | None = None,
        *,
        slots: int = 1,
        wait_seconds: float = 20.0,
    ) -> None:
        self._limits = limits or SandboxLimits()
        self._slots = threading.BoundedSemaphore(slots)
        self._wait_seconds = wait_seconds

    def __call__(self, data: bytes, /) -> PdfDetails:
        """The details of the PDF in ``data``, read in the sandbox.

        Raises :class:`PdfUnreadableError` for a file that cannot be read or that broke a limit,
        and :class:`PdfBusyError` when no slot came free in time.
        """
        if len(data) > MAX_PDF_BYTES:
            raise PdfUnreadableError("The PDF must be 20 MB or smaller.")
        if not self._slots.acquire(timeout=self._wait_seconds):
            raise PdfBusyError
        try:
            return self._run(data)
        finally:
            self._slots.release()

    def _run(self, data: bytes) -> PdfDetails:
        command = [
            sys.executable,
            "-I",  # isolated: no environment variables, user site or current folder on the path
            "-B",  # writes no bytecode (the child may not write files at all)
            "-m",
            __name__,
            *self._limits.as_args(),
        ]
        child = subprocess.Popen(  # noqa: S603 - our own interpreter and module, no shell
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={},
            close_fds=True,
        )
        try:
            output, _ = child.communicate(data, timeout=self._limits.wall_seconds)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()
            log.warning("PDF reader stopped: over %s s", self._limits.wall_seconds)
            raise PdfUnreadableError(TOO_HARD) from None
        return _answer(child.returncode, output)


def _answer(returncode: int, output: bytes) -> PdfDetails:
    """The child's answer, or :class:`PdfUnreadableError` for anything but success."""
    if returncode == UNREADABLE_EXIT:
        raise PdfUnreadableError(_message(output))
    if returncode != 0:
        # A negative code is the signal that ended it: SIGKILL or SIGXCPU for a limit.
        log.warning("PDF reader stopped: exit status %s", returncode)
        raise PdfUnreadableError(TOO_HARD)
    try:
        found = json.loads(output)
        proposals = [Proposal(**item) for item in found["proposals"]]
        return PdfDetails(pages=int(found["pages"]), proposals=proposals)
    except (ValueError, KeyError, TypeError):
        log.warning("PDF reader gave an answer that could not be read")
        raise PdfUnreadableError(TOO_HARD) from None


def _message(output: bytes) -> str:
    try:
        return str(json.loads(output)["error"])
    except (ValueError, KeyError, TypeError):
        return TOO_HARD


# The child --------------------------------------------------------------------------------------


def _limit(memory_bytes: int, cpu_seconds: int, open_files: int) -> None:
    """Hard limits on this process, set before it reads a byte of the PDF."""
    for limit, value in (
        (resource.RLIMIT_AS, memory_bytes),
        (resource.RLIMIT_CPU, cpu_seconds),
        (resource.RLIMIT_NOFILE, open_files),
        (resource.RLIMIT_FSIZE, 0),  # may not write files
        (resource.RLIMIT_CORE, 0),  # and leaves no core dump with the PDF in it
        (resource.RLIMIT_NPROC, 0),  # nor start processes (not enforced for root)
    ):
        resource.setrlimit(limit, (value, value))


def _write(payload: dict[str, Any]) -> None:
    sys.stdout.buffer.write(json.dumps(payload).encode())
    sys.stdout.buffer.flush()


def main(argv: list[str]) -> int:
    """Read one PDF from standard input under the limits given; write its details as JSON."""
    memory_bytes, cpu_seconds, open_files = (int(value) for value in argv)
    _limit(memory_bytes, cpu_seconds, open_files)
    data = sys.stdin.buffer.read(MAX_PDF_BYTES + 1)
    try:
        details = extract(data)
    except PdfUnreadableError as error:
        _write({"error": str(error)})
        return UNREADABLE_EXIT
    _write(asdict(details))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
