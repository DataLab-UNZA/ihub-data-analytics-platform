"""Rate-limit counters in a SQLite file (development, tests, and Cloud Run's one instance).

Each call opens its own connection, so the store is safe from FastAPI's thread pool, and
the file is shared by every worker process on the same disk.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rate_counters (
    key TEXT NOT NULL,
    window_number INTEGER NOT NULL,
    hits INTEGER NOT NULL,
    expires_at REAL NOT NULL,
    PRIMARY KEY (key, window_number)
);
CREATE INDEX IF NOT EXISTS rate_counters_expiry ON rate_counters (expires_at);
"""


class SqliteCounterStore:
    """Counters in the ``rate_counters`` table of one SQLite file."""

    def __init__(self, path: Path) -> None:
        """Open (and if needed create) the file at ``path``."""
        self._path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as con:
            con.executescript(_SCHEMA)

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        con = sqlite3.connect(self._path, timeout=10)
        try:
            with con:
                yield con
        finally:
            con.close()

    def increment(self, key: str, window: int, expires_at: datetime) -> int:
        """Add one to the counter and return its new value."""
        with self._connect() as con:
            row = con.execute(
                "INSERT INTO rate_counters (key, window_number, hits, expires_at) "
                "VALUES (?, ?, 1, ?) ON CONFLICT (key, window_number) "
                "DO UPDATE SET hits = hits + 1 RETURNING hits",
                (key, window, expires_at.timestamp()),
            ).fetchone()
        return int(row[0])

    def count(self, key: str, window: int) -> int:
        """The counter's value (0 when it does not exist)."""
        with self._connect() as con:
            row = con.execute(
                "SELECT hits FROM rate_counters WHERE key = ? AND window_number = ?", (key, window)
            ).fetchone()
        return int(row[0]) if row else 0

    def purge(self, now: datetime) -> None:
        """Drop counters that expired before ``now``."""
        with self._connect() as con:
            con.execute("DELETE FROM rate_counters WHERE expires_at < ?", (now.timestamp(),))
