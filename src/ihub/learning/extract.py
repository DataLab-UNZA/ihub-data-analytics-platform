"""Reading Moodle "Logs" report downloads as they are (ADR-036): the raw step.

Nothing here cleans a value; that is :mod:`ihub.learning.records`. A file without the expected
columns is reported as skipped, so one bad file does not hide the others. The course comes from
the file name (``logs_<course>_<date>.csv``, which is how Moodle names the download).
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

#: The columns every log download must have (Moodle's course "Logs" report layout).
REQUIRED_COLUMNS: tuple[str, ...] = (
    "Time",
    "User full name",
    "Event context",
    "Component",
    "Event name",
    "Description",
)

#: Read when present.
OPTIONAL_COLUMNS: tuple[str, ...] = ("Affected user", "Origin", "IP address")

_COURSE_IN_NAME = re.compile(r"^logs_(?P<course>.+?)_\d{8}", re.IGNORECASE)


@dataclass(frozen=True)
class RawRow:
    """One log row, keyed by column name, with the file and course it came from."""

    file: str
    course: str
    values: dict[str, str]


@dataclass
class RawExtract:
    """Every readable row of a folder, the files read, and the files skipped (with why)."""

    rows: list[RawRow] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def course_from_filename(name: str) -> str:
    """The course code in a Moodle download's name, or the file's own name when it has none."""
    found = _COURSE_IN_NAME.match(name)
    return found.group("course").strip() if found else Path(name).stem


def read_file(path: Path) -> tuple[list[RawRow], str | None]:
    """The rows of one download, or ``([], reason)`` when it cannot be used."""
    course = course_from_filename(path.name)
    try:
        with path.open(encoding="utf-8-sig", newline="") as handle:
            reader = csv.DictReader(handle)
            header = set(reader.fieldnames or ())
            missing = [name for name in REQUIRED_COLUMNS if name not in header]
            if missing:
                return [], f"{path.name}: missing column(s) {', '.join(missing)}"
            wanted = (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS)
            rows = [
                RawRow(path.name, course, {key: (row.get(key) or "").strip() for key in wanted})
                for row in reader
            ]
    except (OSError, UnicodeDecodeError, csv.Error) as error:
        return [], f"{path.name}: could not be read ({type(error).__name__})"
    return rows, None


def read_folder(folder: Path) -> RawExtract:
    """Read every ``.csv`` in ``folder`` (no sub-folders); an absent folder gives nothing."""
    extract = RawExtract()
    if not folder.is_dir():
        return extract
    for path in sorted(folder.glob("*.csv")):
        rows, reason = read_file(path)
        if reason:
            extract.skipped.append(reason)
            continue
        extract.files.append(path.name)
        extract.rows.extend(rows)
    return extract
