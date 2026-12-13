"""Where student records come from (ADR-022).

The dashboard depends on :class:`StudentRecordsSource`, not on a folder, so a later SIS API
or private database is one more class here. :class:`FolderSource` reads the anonymised Excel
extracts in a local, git-ignored folder and caches the cleaned records until a file changes.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path

from ihub.settings import get_settings
from ihub.students.extract import read_folder
from ihub.students.records import Enrolment, clean, deduplicate


@dataclass(frozen=True)
class StudentRecords:
    """Cleaned, de-duplicated enrolments and what happened on the way (counts only)."""

    enrolments: tuple[Enrolment, ...]
    files: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    rows_read: int = 0
    rows_unusable: int = 0
    duplicates_merged: int = 0


def build_records(folder: Path) -> StudentRecords | None:
    """Read, clean and de-duplicate the extracts in ``folder``; None when there are none."""
    extract = read_folder(folder)
    if not extract.rows:
        return None
    cleaned = [clean(row) for row in extract.rows]
    usable = [item for item in cleaned if item is not None]
    unique = deduplicate(usable)
    return StudentRecords(
        enrolments=tuple(unique),
        files=tuple(extract.files),
        skipped=tuple(extract.skipped),
        rows_read=len(extract.rows),
        rows_unusable=len(cleaned) - len(usable),
        duplicates_merged=len(usable) - len(unique),
    )


class StudentRecordsSource(ABC):
    """A place student records can be read from."""

    @abstractmethod
    def load(self) -> StudentRecords | None:
        """Return the records, or None when this source has none."""

    @abstractmethod
    def version(self) -> Hashable:
        """A value that changes whenever the records change, for caches."""


class FolderSource(StudentRecordsSource):
    """The ``.xlsx`` extracts in a local folder, cached until a file is added or changed."""

    def __init__(self, folder: Path) -> None:
        self.folder = Path(folder)
        self._lock = threading.Lock()
        self._cached: tuple[Hashable, StudentRecords | None] | None = None

    def version(self) -> Hashable:
        if not self.folder.is_dir():
            return ()
        return tuple(
            (path.name, path.stat().st_mtime_ns, path.stat().st_size)
            for path in sorted(self.folder.glob("*.xlsx"))
        )

    def load(self) -> StudentRecords | None:
        stamp = self.version()
        with self._lock:
            if self._cached is None or self._cached[0] != stamp:
                self._cached = (stamp, build_records(self.folder))
            return self._cached[1]


StudentRecordsProvider = Callable[[], StudentRecordsSource | None]
"""Returns the source to read, or None when student records are not configured."""


def folder_from_settings() -> StudentRecordsProvider:
    """A provider of the folder at ``IHUB_STUDENT_RECORDS_DIR``, keeping one source per folder."""
    lock = threading.Lock()
    current: list[FolderSource] = []

    def provider() -> StudentRecordsSource:
        folder = Path(get_settings().ihub_student_records_dir)
        with lock:
            if not current or current[0].folder != folder:
                current[:] = [FolderSource(folder)]
            return current[0]

    return provider
