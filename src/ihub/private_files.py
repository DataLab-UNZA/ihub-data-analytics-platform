"""Whether the app can read its private files: the student extracts and the staff roster.

These files are copied to the server by hand and live outside every image and release
(docs/DEPLOYMENT_VM.md, "Private files"). A file the app cannot read looks exactly like a
missing one (the student dashboard shows its sample charts), so the deploy and ``ihub-status``
run ``python -m ihub.private_files`` inside the api container and print what it says.

It reports counts only, never a file name or anything inside a file: its output can end up in a
public workflow log.
"""

from __future__ import annotations

import os
from pathlib import Path

from ihub.settings import Settings, get_settings

#: How to fix a file the app cannot read, on the server (the api container runs as 10001).
FIX = "run: sudo chown 10001:10001 <file> && sudo chmod 600 <file> (docs/DEPLOYMENT_VM.md)"


def _readable(path: Path) -> bool:
    try:
        with path.open("rb") as handle:
            handle.read(1)
    except OSError:
        return False
    return True


def _plural(count: int, word: str) -> str:
    return f"{count} {word}" if count == 1 else f"{count} {word}s"


def _extracts_lines(folder: Path) -> list[str]:
    # A folder the app may not open lists as empty, so it is checked first.
    if folder.is_dir() and not os.access(folder, os.R_OK | os.X_OK):
        return [f"warning: the student extracts folder cannot be opened by the app; {FIX}"]
    extracts = sorted(p for p in folder.glob("*.xlsx") if not p.name.startswith("~$"))
    if not extracts:
        return ["warning: no student extracts: the student dashboard shows its sample charts"]
    readable = sum(_readable(path) for path in extracts)
    lines = [f"student extracts: {readable} of {len(extracts)} readable"]
    if readable < len(extracts):
        unreadable = _plural(len(extracts) - readable, "student extract")
        lines.append(f"warning: {unreadable} cannot be read by the app; {FIX}")
    return lines


def _roster_line(roster: Path) -> str:
    if not roster.exists():
        return "staff roster: none"
    if _readable(roster):
        return "staff roster: readable"
    return f"warning: the staff roster cannot be read by the app; {FIX}"


def report(settings: Settings | None = None) -> list[str]:
    """Lines saying what the app can read; lines that need action start with ``warning:``."""
    settings = settings or get_settings()
    return [
        *_extracts_lines(Path(settings.ihub_student_records_dir)),
        _roster_line(Path(settings.ihub_staff_roster_path)),
    ]


if __name__ == "__main__":
    # It never fails: a server without private files is a valid server.
    for line in report():
        print(line)
