"""Rate-limit counters in PostgreSQL, shared by every API worker (ADR-024, ADR-030).

The table lives in the ``security`` schema. An upsert adds to a counter in one statement,
so two workers counting the same key at once never lose a call.
"""

from __future__ import annotations

from datetime import datetime

from psycopg_pool import ConnectionPool

from ihub.db.postgres import checked_schema, ensure_schema, transaction

_SCHEMA = """
CREATE TABLE IF NOT EXISTS rate_counters (
    key text NOT NULL,
    window_number bigint NOT NULL,
    hits integer NOT NULL,
    expires_at timestamptz NOT NULL,
    PRIMARY KEY (key, window_number)
);
CREATE INDEX IF NOT EXISTS rate_counters_expiry ON rate_counters (expires_at);
"""


class PostgresCounterStore:
    """Counters in the ``rate_counters`` table of the ``security`` schema."""

    def __init__(self, pool: ConnectionPool, schema: str = "security") -> None:
        """Use ``pool``, creating the schema and table if they are missing."""
        self._pool = pool
        self._schema = checked_schema(schema)
        ensure_schema(pool, self._schema, _SCHEMA)

    def increment(self, key: str, window: int, expires_at: datetime) -> int:
        """Add one to the counter and return its new value."""
        with transaction(self._pool, self._schema) as con:
            row = con.execute(
                "INSERT INTO rate_counters (key, window_number, hits, expires_at) "
                "VALUES (%s, %s, 1, %s) ON CONFLICT (key, window_number) "
                "DO UPDATE SET hits = rate_counters.hits + 1 RETURNING hits",
                (key, window, expires_at),
            ).fetchone()
        return int(row["hits"])  # type: ignore[index]

    def count(self, key: str, window: int) -> int:
        """The counter's value (0 when it does not exist)."""
        with transaction(self._pool, self._schema) as con:
            row = con.execute(
                "SELECT hits FROM rate_counters WHERE key = %s AND window_number = %s",
                (key, window),
            ).fetchone()
        return int(row["hits"]) if row else 0  # type: ignore[index]

    def purge(self, now: datetime) -> None:
        """Drop counters that expired before ``now``."""
        with transaction(self._pool, self._schema) as con:
            con.execute("DELETE FROM rate_counters WHERE expires_at < %s", (now,))
