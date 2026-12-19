"""The store each test uses: SQLite by default, PostgreSQL when CI asks for it (ADR-024).

With ``IHUB_TEST_STORE=postgres`` and ``IHUB_TEST_DATABASE_URL`` set, the auth, workspace
and reporting tests run unchanged against PostgreSQL, each store in a fresh schema that is
dropped at the end of the session. That proves both implementations behave the same.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest
from psycopg import sql
from psycopg_pool import ConnectionPool

from ihub.auth.postgres_store import PostgresAuthStore
from ihub.auth.sqlite_store import SqliteAuthStore
from ihub.auth.store import AuthStore
from ihub.db.postgres import pool_for
from ihub.reporting.postgres_store import PostgresReportingStore
from ihub.reporting.sqlite_store import SqliteReportingStore
from ihub.reporting.store import ReportingStore
from ihub.workspace.postgres_store import PostgresWorkspaceStore
from ihub.workspace.sqlite_store import SqliteWorkspaceStore
from ihub.workspace.store import WorkspaceStore

_created: list[str] = []


def database_url_for_tests() -> str | None:
    """The PostgreSQL URL tests may use, or None (the tests that need it are skipped)."""
    return os.environ.get("IHUB_TEST_DATABASE_URL") or None


def use_postgres() -> bool:
    """True when the store-backed tests should run against PostgreSQL."""
    return os.environ.get("IHUB_TEST_STORE") == "postgres" and database_url_for_tests() is not None


def _pool() -> ConnectionPool:
    url = database_url_for_tests()
    assert url is not None, "IHUB_TEST_DATABASE_URL is not set"
    return pool_for(url)


def fresh_schema(prefix: str) -> str:
    """A new, unique schema name, dropped by :func:`drop_test_schemas`."""
    name = f"test_{prefix}_{uuid.uuid4().hex[:12]}"
    _created.append(name)
    return name


def drop_test_schemas() -> None:
    """Drop every schema the session created, each in its own transaction.

    One transaction for all of them takes a lock per table and runs out of PostgreSQL's
    lock table (``max_locks_per_transaction``) once there are a few hundred.
    """
    if not _created:
        return
    with _pool().connection() as con:
        for name in _created:
            con.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))
            con.commit()
    _created.clear()


def auth_store(tmp_path: Path) -> AuthStore:
    if use_postgres():
        return PostgresAuthStore(_pool(), fresh_schema("auth"))
    return SqliteAuthStore(tmp_path / "auth.sqlite")


def workspace_store(tmp_path: Path) -> WorkspaceStore:
    if use_postgres():
        return PostgresWorkspaceStore(_pool(), fresh_schema("workspace"))
    return SqliteWorkspaceStore(tmp_path / "workspace.sqlite")


def reporting_store(tmp_path: Path) -> ReportingStore:
    if use_postgres():
        return PostgresReportingStore(_pool(), fresh_schema("reporting"))
    return SqliteReportingStore(tmp_path / "reporting.sqlite")


#: For the few tests that open the SQLite file itself; PostgreSQL has its own versions of
#: them in tests/test_postgres_stores.py.
sqlite_only = pytest.mark.skipif(
    use_postgres(), reason="checks the SQLite file; see tests/test_postgres_stores.py"
)
