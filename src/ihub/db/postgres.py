"""PostgreSQL connections for the app's stores (ADR-024).

One connection pool per database URL is shared by every store in the process. Each store
keeps its tables in its own schema (``auth``, ``workspace``, ``reporting``), so a person
browsing the database (DBeaver) sees them grouped, and tests can give each store a fresh
schema. :func:`transaction` sets the store's schema for one transaction and commits it, or
rolls it back if the block raises.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg import sql
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_pools: dict[str, ConnectionPool] = {}
_pools_lock = threading.Lock()


def pool_for(url: str, *, max_size: int = 10) -> ConnectionPool:
    """The process's pool for ``url``, opened on first use.

    Sessions run in UTC, so stored times come back as UTC. Broken connections (for example
    after PostgreSQL restarts) are checked and replaced before use.
    """
    with _pools_lock:
        pool = _pools.get(url)
        if pool is None:
            pool = ConnectionPool(
                url,
                min_size=1,
                max_size=max_size,
                kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"},
                check=ConnectionPool.check_connection,
                name="ihub",
                open=True,
            )
            _pools[url] = pool
        return pool


def close_pools() -> None:
    """Close every pool (at shutdown, and between tests)."""
    with _pools_lock:
        for pool in _pools.values():
            pool.close()
        _pools.clear()


def checked_schema(name: str) -> str:
    """``name`` if it is a plain lower-case identifier, else ValueError."""
    if not _SCHEMA_NAME.match(name):
        raise ValueError(f"Not a valid schema name: {name!r}")
    return name


@contextmanager
def transaction(pool: ConnectionPool, schema: str) -> Iterator[psycopg.Connection]:
    """One transaction with ``schema`` first on the search path."""
    with pool.connection() as con:
        con.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        yield con


def ensure_schema(pool: ConnectionPool, schema: str, ddl: str) -> None:
    """Create ``schema`` and run ``ddl`` (idempotent statements) inside it.

    An advisory lock serialises this, so several processes starting together cannot race.
    """
    with pool.connection() as con:
        con.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ihub.schema.{schema}",))
        con.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        con.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        con.execute(ddl)
