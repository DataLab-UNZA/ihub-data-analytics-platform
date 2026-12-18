"""PostgreSQL connections for the app's stores (ADR-024).

One connection pool per database URL is shared by every store in the process. Each store
keeps its tables in its own schema (``auth``, ``workspace``, ``reporting``), so a person
browsing the database (DBeaver) sees them grouped, and tests can give each store a fresh
schema. :func:`transaction` sets the store's schema for one transaction and commits it, or
rolls it back if the block raises.

Two logins use these pools (ADR-032). The database owner runs ``python -m ihub.db.migrate``
once per deploy, which creates every schema and table. The API connects as the app login,
which may read and change rows but not create, alter or drop anything; for it,
:func:`ensure_schema` only checks that the schema is there.
"""

from __future__ import annotations

import re
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import LiteralString

import psycopg
from psycopg import sql
from psycopg.rows import dict_row, tuple_row
from psycopg_pool import ConnectionPool

_SCHEMA_NAME = re.compile(r"^[a-z_][a-z0-9_]{0,62}$")
_pools: dict[str, ConnectionPool[psycopg.Connection]] = {}
_pools_lock = threading.Lock()


class SchemaNotReadyError(RuntimeError):
    """A store's schema is missing and this login may not create it.

    The API's login cannot create schemas (ADR-032): ``python -m ihub.db.migrate``, run as
    the database owner, creates them before the API starts.
    """


def pool_for(url: str, *, max_size: int = 10) -> ConnectionPool[psycopg.Connection]:
    """The process's pool for ``url``, opened on first use.

    Sessions run in UTC, so stored times come back as UTC. Broken connections (for example
    after PostgreSQL restarts) are checked and replaced before use.
    """
    with _pools_lock:
        pool = _pools.get(url)
        if pool is None:
            pool = ConnectionPool(
                url,
                connection_class=psycopg.Connection,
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


def may_create(con: psycopg.Connection) -> bool:
    """True when the connected login may create schemas in this database (the owner)."""
    row = (
        con.cursor(row_factory=tuple_row)
        .execute("SELECT has_database_privilege(current_database(), 'CREATE')")
        .fetchone()
    )
    return bool(row and row[0])


def ensure_schema(pool: ConnectionPool, schema: str, ddl: LiteralString) -> None:
    """Create ``schema`` and run ``ddl`` (idempotent statements) inside it.

    An advisory lock serialises this, so several processes starting together cannot race.
    A login that may not create schemas (the app's, ADR-032) only checks that the schema
    exists, and raises :class:`SchemaNotReadyError` if it does not.
    """
    with pool.connection() as con:
        if not may_create(con):
            _require_schema(con, schema)
            return
        con.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (f"ihub.schema.{schema}",))
        con.execute(sql.SQL("CREATE SCHEMA IF NOT EXISTS {}").format(sql.Identifier(schema)))
        con.execute(sql.SQL("SET LOCAL search_path TO {}").format(sql.Identifier(schema)))
        con.execute(ddl)


def _require_schema(con: psycopg.Connection, schema: str) -> None:
    row = (
        con.cursor(row_factory=tuple_row)
        .execute("SELECT to_regnamespace(%s) IS NOT NULL", (schema,))
        .fetchone()
    )
    if not (row and row[0]):
        raise SchemaNotReadyError(
            f"The {schema} schema is missing and this database login may not create it: "
            "run python -m ihub.db.migrate as the database owner first."
        )
