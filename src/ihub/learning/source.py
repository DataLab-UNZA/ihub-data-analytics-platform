"""Where learning logs come from (ADR-036).

The dashboard depends on :class:`LearningLogSource`, not on a folder, so a later Moodle web
service or read-only database is one more class here. :class:`FolderSource` reads the course
log downloads in a local, git-ignored folder and caches the cleaned events until a file changes.
"""

from __future__ import annotations

import secrets
import threading
from abc import ABC, abstractmethod
from collections.abc import Callable, Hashable
from dataclasses import dataclass
from pathlib import Path

from ihub.learning.extract import read_folder
from ihub.learning.records import Event, Pseudonymiser, clean, course_titles, deduplicate
from ihub.settings import get_settings

_FALLBACK_KEY = secrets.token_bytes(32)
"""Used when no auth secret is set (development). It lives only in this process, which is
enough: hashes are never stored, only recomputed when the files are read."""


@dataclass(frozen=True)
class LearningRecords:
    """Learner events (staff and Moodle's own actions set aside) and what happened on the way."""

    events: tuple[Event, ...]
    course_titles: dict[str, str]
    files: tuple[str, ...] = ()
    skipped: tuple[str, ...] = ()
    rows_read: int = 0
    rows_unusable: int = 0
    duplicates_merged: int = 0
    system_events: int = 0
    staff_accounts: int = 0


def pseudonym_key() -> bytes:
    """The key that turns Moodle user ids into hashes: derived from the auth secret."""
    secret = get_settings().ihub_auth_secret
    if secret is None:
        return _FALLBACK_KEY
    return secret.get_secret_value().encode() + b"|learning-pseudonyms"


def build_records(folder: Path, key: bytes) -> LearningRecords | None:
    """Read, clean and de-duplicate the logs in ``folder``; None when there are none."""
    extract = read_folder(folder)
    if not extract.rows:
        return None
    pseudonym = Pseudonymiser(key)
    per_course: dict[str, dict[str, list[Event]]] = {}
    unusable = 0
    for row in extract.rows:
        event = clean(row, pseudonym)
        if event is None:
            unusable += 1
            continue
        per_course.setdefault(row.course, {}).setdefault(row.file, []).append(event)

    merged_total = 0
    every: list[Event] = []
    for files in per_course.values():
        merged, repeated = deduplicate(files)
        every.extend(merged)
        merged_total += repeated

    staff = {e.learner for e in every if e.staff_marker and e.learner}
    people = [e for e in every if e.learner is not None and e.learner not in staff]
    return LearningRecords(
        events=tuple(sorted(people, key=lambda e: (e.when, e.course))),
        course_titles=course_titles(extract.rows),
        files=tuple(extract.files),
        skipped=tuple(extract.skipped),
        rows_read=len(extract.rows),
        rows_unusable=unusable,
        duplicates_merged=merged_total,
        system_events=sum(1 for e in every if e.learner is None),
        staff_accounts=len(staff),
    )


class LearningLogSource(ABC):
    """A place learning logs can be read from."""

    @abstractmethod
    def load(self) -> LearningRecords | None:
        """Return the records, or None when this source has none."""

    @abstractmethod
    def version(self) -> Hashable:
        """A value that changes whenever the records change, for caches."""


class FolderSource(LearningLogSource):
    """The ``.csv`` downloads in a local folder, cached until a file is added or changed."""

    def __init__(self, folder: Path, key: Callable[[], bytes] = pseudonym_key) -> None:
        self.folder = Path(folder)
        self._key = key
        self._lock = threading.Lock()
        self._cached: tuple[Hashable, LearningRecords | None] | None = None

    def version(self) -> Hashable:
        """The name, time and size of every log file, which change when the files do."""
        if not self.folder.is_dir():
            return ()
        return tuple(
            (path.name, path.stat().st_mtime_ns, path.stat().st_size)
            for path in sorted(self.folder.glob("*.csv"))
        )

    def load(self) -> LearningRecords | None:
        """The cleaned records, rebuilt only when a file has changed."""
        stamp = self.version()
        with self._lock:
            if self._cached is None or self._cached[0] != stamp:
                self._cached = (stamp, build_records(self.folder, self._key()))
            return self._cached[1]


LearningLogsProvider = Callable[[], LearningLogSource | None]
"""Returns the source to read, or None when learning logs are not configured."""


def folder_from_settings() -> LearningLogsProvider:
    """A provider of the folder at ``IHUB_LEARNING_LOGS_DIR``, keeping one source per folder."""
    lock = threading.Lock()
    current: list[FolderSource] = []

    def provider() -> LearningLogSource:
        folder = Path(get_settings().ihub_learning_logs_dir)
        with lock:
            if not current or current[0].folder != folder:
                current[:] = [FolderSource(folder)]
            return current[0]

    return provider
