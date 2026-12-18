"""The app's least-privilege PostgreSQL login and the migration job (ADR-032, M6).

The migration runs as the owner and creates the schemas and the app login; the API then
connects as that login. These tests prove the login can do the app's work through the real
stores and is refused everything else: creating, altering, dropping or truncating tables,
rewriting the audit logs, disabling their triggers and reading the research mart. They need
``IHUB_TEST_DATABASE_URL`` (CI provides it) and a login there that may create roles.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from psycopg.conninfo import make_conninfo
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool
from pydantic import SecretStr

from ihub import storage
from ihub.auth.postgres_store import PostgresAuthStore
from ihub.db import migrate as migration
from ihub.db.postgres import SchemaNotReadyError, ensure_schema, pool_for, transaction
from ihub.reporting.models import AuditEvent
from ihub.reporting.postgres_store import PostgresReportingStore
from ihub.security.postgres_store import PostgresCounterStore
from ihub.settings import Settings
from ihub.workspace.models import Dashboard
from ihub.workspace.postgres_store import PostgresWorkspaceStore
from tests.auth_helpers import make_harness
from tests.store_backends import database_url_for_tests, fresh_schema

URL = database_url_for_tests()
needs_postgres = pytest.mark.skipif(URL is None, reason="IHUB_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 12, 17, 9, 0, tzinfo=UTC)


@dataclass
class World:
    """Store schemas made by the owner, and a pool connected as the app login."""

    schemas: dict[str, str]
    role: str
    password: str
    app: ConnectionPool
    owner: ConnectionPool

    def as_app(self, statement: str, schema: str) -> None:
        with transaction(self.app, schema) as con:
            con.execute(statement)  # type: ignore[arg-type]


def _drop_role(owner: ConnectionPool, role: str) -> None:
    with owner.connection() as con:
        con.execute(sql.SQL("DROP OWNED BY {}").format(sql.Identifier(role)))
        con.execute(sql.SQL("DROP ROLE {}").format(sql.Identifier(role)))


@pytest.fixture
def world() -> Iterator[World]:
    assert URL is not None
    owner = pool_for(URL)
    role = f"test_app_{uuid.uuid4().hex[:10]}"
    password = uuid.uuid4().hex
    schemas = migration.create_schemas(owner, {s: fresh_schema(s) for s in storage.POSTGRES_STORES})
    migration.ensure_app_login(owner, migration.AppLogin(role, SecretStr(password)), schemas)
    app = ConnectionPool(
        make_conninfo(URL, user=role, password=password),
        min_size=1,
        max_size=2,
        kwargs={"row_factory": dict_row, "options": "-c timezone=UTC"},
        open=True,
    )
    try:
        yield World(schemas, role, password, app, owner)
    finally:
        app.close()
        _drop_role(owner, role)


@needs_postgres
def test_the_app_login_runs_every_store_without_creating_anything(
    world: World, tmp_path: Path
) -> None:
    s = world.schemas
    h = make_harness(tmp_path, store=PostgresAuthStore(world.app, s["auth"]))
    assert h.sign_in_by_email().access_token
    workspace = PostgresWorkspaceStore(world.app, s["workspace"])
    workspace.dashboards.save(Dashboard("d1", "Mine", "u1", NOW, NOW))
    workspace.dashboards.delete("d1")
    reporting = PostgresReportingStore(world.app, s["reporting"])
    reporting.record(AuditEvent(NOW, "u1", "CREATE", "entry", "e1", None, {}))
    assert [event.entity_id for event in reporting.events()] == ["e1"]
    counters = PostgresCounterStore(world.app, s["security"])
    assert counters.increment("k", 1, NOW + timedelta(minutes=1)) == 1
    counters.purge(NOW + timedelta(hours=1))


@needs_postgres
@pytest.mark.parametrize(
    ("store", "statement"),
    [
        ("auth", "CREATE TABLE stolen (i int)"),
        ("auth", "DROP TABLE users"),
        ("auth", "ALTER TABLE users ADD COLUMN x int"),
        ("auth", "TRUNCATE refresh_tokens"),
        ("auth", "UPDATE auth_events SET detail = '{}'"),
        ("auth", "DELETE FROM auth_events"),
        ("reporting", "UPDATE audit_log SET actor_id = 'x'"),
        ("reporting", "DELETE FROM audit_log"),
        ("reporting", "ALTER TABLE audit_log DISABLE TRIGGER audit_log_no_change"),
        (
            "reporting",
            "CREATE OR REPLACE FUNCTION audit_log_is_append_only() "
            "RETURNS trigger LANGUAGE sql AS 'SELECT NULL'",
        ),
        ("workspace", "COMMENT ON TABLE dashboards IS 'mine now'"),
        ("security", "CREATE SCHEMA elsewhere"),
    ],
)
def test_the_app_login_cannot_change_the_database_or_rewrite_history(
    world: World, store: str, statement: str
) -> None:
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        world.as_app(statement, world.schemas[store])


@needs_postgres
def test_the_app_login_cannot_read_the_research_mart(world: World) -> None:
    mart = fresh_schema("marts")
    with world.owner.connection() as con:
        con.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(mart)))
        con.execute(sql.SQL("CREATE TABLE {} (i int)").format(sql.Identifier(mart, "fact")))
    with pytest.raises(psycopg.errors.InsufficientPrivilege):
        world.as_app(f"SELECT * FROM {mart}.fact", mart)


@needs_postgres
def test_the_login_has_no_special_powers_and_has_limits(world: World) -> None:
    with world.owner.connection() as con:
        role = con.execute(
            "SELECT rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls, "
            "rolinherit, rolconnlimit, rolconfig FROM pg_roles WHERE rolname = %s",
            (world.role,),
        ).fetchone()
    assert role is not None
    assert not any(role[k] for k in ("rolsuper", "rolcreatedb", "rolcreaterole"))  # type: ignore[index]
    assert not any(role[k] for k in ("rolreplication", "rolbypassrls", "rolinherit"))  # type: ignore[index]
    assert role["rolconnlimit"] == 40  # type: ignore[index]
    assert "statement_timeout=60s" in role["rolconfig"]  # type: ignore[index]


@needs_postgres
def test_a_rerun_takes_away_privileges_added_by_hand(world: World) -> None:
    auth = world.schemas["auth"]
    with world.owner.connection() as con:
        con.execute(
            sql.SQL("GRANT CREATE ON SCHEMA {} TO {}").format(
                sql.Identifier(auth), sql.Identifier(world.role)
            )
        )
        con.execute(
            sql.SQL("GRANT TRUNCATE, UPDATE ON {} TO {}").format(
                sql.Identifier(auth, "auth_events"), sql.Identifier(world.role)
            )
        )
    login = migration.AppLogin(world.role, SecretStr(world.password))
    migration.ensure_app_login(world.owner, login, world.schemas)
    for statement in ("CREATE TABLE stolen (i int)", "TRUNCATE auth_events"):
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            world.as_app(statement, auth)


@needs_postgres
def test_the_app_login_is_told_to_run_the_migration_when_a_schema_is_missing(
    world: World,
) -> None:
    with pytest.raises(SchemaNotReadyError, match=r"ihub\.db\.migrate"):
        ensure_schema(world.app, fresh_schema("auth"), "SELECT 1")


@needs_postgres
def test_migrate_refuses_the_app_login(world: World) -> None:
    assert URL is not None
    app_url = make_conninfo(URL, user=world.role, password=world.password)
    settings = Settings(_env_file=None, ihub_database_url=SecretStr(app_url))
    with pytest.raises(migration.MigrationError, match="owner"):
        migration.migrate(settings)


@needs_postgres
def test_migrate_creates_the_default_schemas_and_the_login(monkeypatch) -> None:
    assert URL is not None
    role = f"test_app_{uuid.uuid4().hex[:10]}"
    settings = Settings(
        _env_file=None,
        ihub_database_url=SecretStr(URL),
        ihub_app_db_role=role,
        ihub_app_db_password=SecretStr("a-strong-password"),
    )
    try:
        assert role in migration.migrate(settings)
        monkeypatch.setattr(migration, "get_settings", lambda: settings)
        assert migration.main() == 0  # a second run changes nothing and succeeds
        with pool_for(URL).connection() as con:
            granted = con.execute(
                "SELECT has_schema_privilege(%s, 'auth', 'USAGE') AS usage, "
                "has_schema_privilege(%s, 'auth', 'CREATE') AS create",
                (role, role),
            ).fetchone()
        assert granted == {"usage": True, "create": False}
    finally:
        _drop_role(pool_for(URL), role)


@needs_postgres
def test_without_a_password_migrate_only_creates_the_schemas() -> None:
    assert URL is not None
    settings = Settings(_env_file=None, ihub_database_url=SecretStr(URL))
    assert "no app login" in migration.migrate(settings)


def test_without_postgres_there_is_nothing_to_migrate() -> None:
    assert "nothing to do" in migration.migrate(Settings(_env_file=None))


def test_a_failed_migration_exits_with_status_2(monkeypatch) -> None:
    def fail(_: Settings) -> str:
        raise migration.MigrationError("not the owner")

    monkeypatch.setattr(migration, "migrate", fail)
    monkeypatch.setattr(migration, "get_settings", lambda: Settings(_env_file=None))
    assert migration.main() == 2
