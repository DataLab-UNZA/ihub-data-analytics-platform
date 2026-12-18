"""Chooses where the app keeps its own data: PostgreSQL or SQLite (ADR-024).

The single place that knows the concrete stores. With ``IHUB_DATABASE_URL`` set (the VM),
accounts, saved charts and reporting live in PostgreSQL, one schema each. Without it (local
development and tests), each lives in its own SQLite file. Everything else depends only on
the store protocols (``AuthStore``, ``WorkspaceStore``, ``ReportingStore``,
``CounterStore``).

:data:`POSTGRES_STORES` names every PostgreSQL store and its schema, so the migration job
(``python -m ihub.db.migrate``, ADR-032) prepares exactly the schemas the app uses.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from types import MappingProxyType

from psycopg_pool import ConnectionPool

from ihub.auth.postgres_store import PostgresAuthStore
from ihub.auth.sqlite_store import SqliteAuthStore
from ihub.auth.store import AuthStore
from ihub.db.postgres import pool_for
from ihub.reporting.postgres_store import PostgresReportingStore
from ihub.reporting.sqlite_store import SqliteReportingStore
from ihub.reporting.store import ReportingStore
from ihub.security.postgres_store import PostgresCounterStore
from ihub.security.ratelimit import CounterStore
from ihub.security.sqlite_store import SqliteCounterStore
from ihub.settings import Settings
from ihub.workspace.postgres_store import PostgresWorkspaceStore
from ihub.workspace.sqlite_store import SqliteWorkspaceStore
from ihub.workspace.store import WorkspaceStore

POSTGRES_STORES: Mapping[str, Callable[[ConnectionPool, str], object]] = MappingProxyType(
    {
        "auth": PostgresAuthStore,
        "workspace": PostgresWorkspaceStore,
        "reporting": PostgresReportingStore,
        "security": PostgresCounterStore,
    }
)
"""Each PostgreSQL store by its default schema; building one creates its tables."""


def database_url(settings: Settings) -> str | None:
    """The PostgreSQL URL, or None when the app keeps its data in SQLite files."""
    url = settings.ihub_database_url
    value = url.get_secret_value().strip() if url is not None else ""
    return value or None


def is_durable(settings: Settings) -> bool:
    """True when the app's data is in PostgreSQL, which survives restarts and is backed up."""
    return database_url(settings) is not None


def auth_store(settings: Settings) -> AuthStore:
    """Accounts, sign-in tokens, email codes, photos and the sign-in audit log."""
    url = database_url(settings)
    if url is not None:
        return PostgresAuthStore(pool_for(url))
    return SqliteAuthStore(settings.ihub_auth_db_path)


def workspace_store(settings: Settings) -> WorkspaceStore:
    """Saved charts and dashboards."""
    url = database_url(settings)
    if url is not None:
        return PostgresWorkspaceStore(pool_for(url))
    return SqliteWorkspaceStore(settings.ihub_workspace_db_path)


def reporting_store(settings: Settings) -> ReportingStore:
    """Quarterly reporting entries, assignments, periods and their audit log."""
    url = database_url(settings)
    if url is not None:
        return PostgresReportingStore(pool_for(url))
    return SqliteReportingStore(settings.ihub_reporting_db_path)


def rate_counter_store(settings: Settings) -> CounterStore:
    """Rate-limit counters, shared by every API worker (ADR-030)."""
    url = database_url(settings)
    if url is not None:
        return PostgresCounterStore(pool_for(url))
    return SqliteCounterStore(settings.ihub_security_db_path)
