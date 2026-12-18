"""Prepares the app's PostgreSQL database and its least-privilege login (ADR-032).

``python -m ihub.db.migrate`` runs once per deploy, before the API starts, as the database
owner (the ``migrate`` job of ``deploy/vm/compose.yaml``, with the owner's URL from
``owner.env``). It:

1. creates every store's schema and tables, by building each store of
   :data:`ihub.storage.POSTGRES_STORES` (each store keeps its own DDL);
2. creates the app login (``IHUB_APP_DB_ROLE``, password ``IHUB_APP_DB_PASSWORD``), or brings
   an existing one back to the settings below;
3. gives it exactly what the app needs: ``USAGE`` on the store schemas, ``SELECT``,
   ``INSERT``, ``UPDATE`` and ``DELETE`` on their tables, and no ``UPDATE`` or ``DELETE`` on
   the audit logs (:data:`APPEND_ONLY`). It gets nothing on the research mart (``marts``,
   ``meta``), cannot create, alter, drop or truncate anything, and cannot disable the audit
   log's triggers, which only an owner can.

Every step is idempotent, and the grants are rebuilt on each run, so a privilege added by
hand is taken away again.

Design: the grants are data (:data:`APPEND_ONLY`, :data:`TABLE_PRIVILEGES`) read by one
function, so the tests check the same table the server gets (Information Expert); the
stores are reached through the registry in :mod:`ihub.storage` (Protected Variations), so a
new store is covered by adding it there.
"""

from __future__ import annotations

import logging
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import LiteralString

import psycopg
from psycopg import sql
from psycopg.rows import tuple_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from ihub.db.postgres import checked_schema, may_create, pool_for
from ihub.settings import Settings, get_settings
from ihub.storage import POSTGRES_STORES, database_url

logger = logging.getLogger(__name__)

TABLE_PRIVILEGES: tuple[LiteralString, ...] = ("SELECT", "INSERT", "UPDATE", "DELETE")
"""What the app login may do to the rows of every store table."""

APPEND_ONLY: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {"auth": ("auth_events",), "reporting": ("audit_log",)}
)
"""Tables, by store, that the app login may only read and add to (audit logs)."""


class MigrationError(Exception):
    """The database could not be prepared (for example, the login is not the owner)."""


@dataclass(frozen=True)
class AppLogin:
    """The API's login and the limits PostgreSQL holds it to.

    ``connection_limit`` covers two API workers with a pool of 10 each, with room to spare;
    ``statement_timeout`` stops one runaway query holding a connection (ADR-028, row 1).
    """

    role: str
    password: SecretStr
    connection_limit: int = 40
    statement_timeout: str = "60s"
    idle_in_transaction_timeout: str = "60s"


def create_schemas(
    pool: ConnectionPool, schemas: Mapping[str, str] | None = None
) -> dict[str, str]:
    """Create every store's schema and tables; return the schema of each store.

    ``schemas`` replaces the default schema of some stores (tests use fresh ones).
    """
    chosen = {store: checked_schema((schemas or {}).get(store, store)) for store in POSTGRES_STORES}
    for store, build in POSTGRES_STORES.items():
        build(pool, chosen[store])
        logger.info("schema %s is ready", chosen[store])
    return chosen


def ensure_app_login(pool: ConnectionPool, login: AppLogin, schemas: Mapping[str, str]) -> None:
    """Create or update ``login`` and give it exactly the app's privileges on ``schemas``."""
    with pool.connection() as con:
        con.execute("SELECT pg_advisory_xact_lock(hashtext('ihub.app_login'))")
        _create_or_alter_role(con, login)
        role = sql.Identifier(login.role)
        con.execute(
            sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                sql.Identifier(_database_name(con)), role
            )
        )
        for store, schema in schemas.items():
            _grant_schema(con, role, schema, APPEND_ONLY.get(store, ()))
    logger.info("login %s may use %s", login.role, ", ".join(schemas.values()))


def _create_or_alter_role(con: psycopg.Connection, login: AppLogin) -> None:
    exists = con.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (login.role,)).fetchone()
    role = sql.Identifier(login.role)
    # PASSWORD takes no bound parameter; sql.Literal quotes it safely.
    con.execute(
        sql.SQL(
            "{} ROLE {} WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION "
            "NOBYPASSRLS NOINHERIT CONNECTION LIMIT {} PASSWORD {}"
        ).format(
            sql.SQL("ALTER" if exists else "CREATE"),
            role,
            sql.Literal(login.connection_limit),
            sql.Literal(login.password.get_secret_value()),
        )
    )
    for name, value in (
        ("statement_timeout", login.statement_timeout),
        ("idle_in_transaction_session_timeout", login.idle_in_transaction_timeout),
    ):
        con.execute(
            sql.SQL("ALTER ROLE {} SET {} = {}").format(
                role, sql.Identifier(name), sql.Literal(value)
            )
        )


def _database_name(con: psycopg.Connection) -> str:
    row = con.cursor(row_factory=tuple_row).execute("SELECT current_database()")
    name = row.fetchone()
    if name is None:  # pragma: no cover - PostgreSQL always answers
        raise MigrationError("PostgreSQL did not name the current database")
    return str(name[0])


def _grant_schema(
    con: psycopg.Connection, role: sql.Identifier, schema: str, append_only: Sequence[str]
) -> None:
    target = sql.Identifier(schema)
    privileges = sql.SQL(", ").join(sql.SQL(p) for p in TABLE_PRIVILEGES)
    for statement in (
        sql.SQL("REVOKE ALL ON SCHEMA {} FROM {}"),
        sql.SQL("GRANT USAGE ON SCHEMA {} TO {}"),
        sql.SQL("REVOKE ALL ON ALL TABLES IN SCHEMA {} FROM {}"),
        sql.SQL("GRANT {privileges} ON ALL TABLES IN SCHEMA {} TO {}"),
        sql.SQL("REVOKE ALL ON ALL SEQUENCES IN SCHEMA {} FROM {}"),
        sql.SQL("GRANT USAGE, SELECT ON ALL SEQUENCES IN SCHEMA {} TO {}"),
    ):
        con.execute(statement.format(target, role, privileges=privileges))
    for table in append_only:
        con.execute(
            sql.SQL("REVOKE UPDATE, DELETE ON {} FROM {}").format(
                sql.Identifier(schema, table), role
            )
        )


def migrate(settings: Settings) -> str:
    """Prepare the database named by ``settings``; return what was done, in one line."""
    url = database_url(settings)
    if url is None:
        return "IHUB_DATABASE_URL is not set: the app keeps its data in SQLite, nothing to do"
    pool = pool_for(url)
    with pool.connection() as con:
        if not may_create(con):
            raise MigrationError(
                "This login may not create schemas: run the migration with the database "
                "owner's URL (owner.env), not the app's."
            )
    schemas = create_schemas(pool)
    password = settings.ihub_app_db_password
    if password is None or not password.get_secret_value().strip():
        return (
            "schemas ready; IHUB_APP_DB_PASSWORD is not set, so no app login was made "
            "(re-run install.sh to switch the API to it)"
        )
    ensure_app_login(pool, AppLogin(settings.ihub_app_db_role, password), schemas)
    return f"schemas ready; the API's login {settings.ihub_app_db_role} is up to date"


def main() -> int:
    """Run :func:`migrate` with the environment's settings; 0 on success, 2 on failure."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        logger.info("%s", migrate(get_settings()))
    except (MigrationError, psycopg.Error):
        logger.exception("database migration failed")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
