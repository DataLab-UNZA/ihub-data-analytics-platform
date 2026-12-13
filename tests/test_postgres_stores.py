"""PostgreSQL-only checks of the app's stores and the store choice (ADR-024).

The behaviour shared with SQLite is covered by running the auth, workspace and reporting
tests with ``IHUB_TEST_STORE=postgres``. These tests cover what needs the database itself:
the unique index, the append-only audit log, hashed refresh tokens, durability and the
store choice in ``ihub.storage``. They need ``IHUB_TEST_DATABASE_URL`` (CI provides it).
"""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

import psycopg
import pytest
from pydantic import SecretStr

from ihub import storage
from ihub.auth.postgres_store import PostgresAuthStore
from ihub.auth.sqlite_store import SqliteAuthStore
from ihub.db.postgres import checked_schema, pool_for, transaction
from ihub.reporting.models import AuditEvent, Entry, EntryKind, EntryStatus, Period
from ihub.reporting.postgres_store import PostgresReportingStore
from ihub.reporting.store import DuplicateEntryError
from ihub.settings import Settings
from ihub.workspace.postgres_store import PostgresWorkspaceStore
from tests.auth_helpers import make_harness
from tests.store_backends import database_url_for_tests, fresh_schema

URL = database_url_for_tests()
needs_postgres = pytest.mark.skipif(URL is None, reason="IHUB_TEST_DATABASE_URL is not set")
NOW = datetime(2026, 12, 13, 8, 30, tzinfo=UTC)


def _entry(entry_id: str, dedupe_key: str | None = "doi:10.1/x", kind: str = "publication"):
    return Entry(
        entry_id=entry_id,
        period=Period(2026, 4),
        school_id="unza/sci",
        department_id="unza/sci/chem",
        kind=EntryKind(kind),
        status=EntryStatus.DRAFT,
        author_id="author",
        data={"title": "A paper", "amount": 1500.5},
        dedupe_key=dedupe_key,
        version=1,
        created_at=NOW,
        updated_at=NOW,
    )


def _event(entity_id: str) -> AuditEvent:
    return AuditEvent(NOW, "author", "CREATE", "entry", entity_id, None, {"status": "draft"})


@pytest.fixture
def reporting() -> tuple[PostgresReportingStore, str]:
    assert URL is not None
    schema = fresh_schema("reporting")
    return PostgresReportingStore(pool_for(URL), schema), schema


@needs_postgres
def test_the_unique_index_refuses_a_duplicate_even_without_the_service(reporting) -> None:
    store, schema = reporting
    store.add_entry(_entry("first"), _event("first"))
    with pytest.raises(DuplicateEntryError):
        store.add_entry(_entry("second"), _event("second"))
    assert URL is not None
    with transaction(pool_for(URL), schema) as con, pytest.raises(psycopg.errors.UniqueViolation):
        con.execute(
            "INSERT INTO entries SELECT 'copy', year, quarter, school_id, department_id, kind, "
            "status, author_id, data, dedupe_key, version, created_at, updated_at, "
            "submitted_at, reviewed_at, reviewed_by, review_note FROM entries "
            "WHERE entry_id = 'first'"
        )


@needs_postgres
@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_log SET actor_id = 'x'", "DELETE FROM audit_log", "TRUNCATE audit_log"],
)
def test_the_audit_log_cannot_be_rewritten(reporting, statement: str) -> None:
    store, schema = reporting
    store.add_entry(_entry("e1"), _event("e1"))
    assert URL is not None
    with transaction(pool_for(URL), schema) as con, pytest.raises(psycopg.errors.RaiseException):
        con.execute(statement)
    assert [event.entity_id for event in store.events()] == ["e1"]


@needs_postgres
def test_records_survive_a_new_store_and_keep_their_types(reporting) -> None:
    store, schema = reporting
    store.add_entry(_entry("e1"), _event("e1"))
    assert URL is not None
    reopened = PostgresReportingStore(pool_for(URL), schema)
    entry = reopened.get_entry("e1")
    assert entry == _entry("e1")
    assert entry is not None and entry.created_at.utcoffset() is not None


@needs_postgres
def test_kinds_no_longer_collected_are_kept_but_not_read(reporting) -> None:
    store, schema = reporting
    store.add_entry(_entry("e1"), _event("e1"))
    assert URL is not None
    with transaction(pool_for(URL), schema) as con:
        con.execute(
            "INSERT INTO entries SELECT 'old', year, quarter, school_id, department_id, "
            "'equipment', status, author_id, data, 'equipment:oven', version, created_at, "
            "updated_at, submitted_at, reviewed_at, reviewed_by, review_note FROM entries "
            "WHERE entry_id = 'e1'"
        )
    assert store.get_entry("old") is None
    with transaction(pool_for(URL), schema) as con:
        assert con.execute("SELECT count(*) AS n FROM entries").fetchone()["n"] == 2  # type: ignore[index]


@needs_postgres
def test_refresh_tokens_are_stored_only_as_hashes(tmp_path: Path) -> None:
    assert URL is not None
    schema = fresh_schema("auth")
    h = make_harness(tmp_path, store=PostgresAuthStore(pool_for(URL), schema))
    token = h.sign_in_by_email().refresh_token
    with transaction(pool_for(URL), schema) as con:
        rows = con.execute("SELECT * FROM refresh_tokens").fetchall()
    assert rows and all(token not in str(value) for row in rows for value in row.values())


@needs_postgres
def test_each_store_keeps_its_tables_in_its_own_schema() -> None:
    assert URL is not None
    names = {fresh_schema(kind): kind for kind in ("auth", "workspace", "reporting")}
    schema_of = {kind: name for name, kind in names.items()}
    PostgresAuthStore(pool_for(URL), schema_of["auth"])
    PostgresWorkspaceStore(pool_for(URL), schema_of["workspace"])
    PostgresReportingStore(pool_for(URL), schema_of["reporting"])
    with pool_for(URL).connection() as con:
        rows = con.execute(
            "SELECT table_schema, table_name FROM information_schema.tables "
            "WHERE table_schema = ANY(%s)",
            (list(names),),
        ).fetchall()
    tables = {(names[row["table_schema"]], row["table_name"]) for row in rows}  # type: ignore[index]
    assert ("auth", "users") in tables
    assert ("workspace", "dashboards") in tables
    assert ("reporting", "audit_log") in tables


def test_schema_names_must_be_plain_identifiers() -> None:
    assert checked_schema("auth") == "auth"
    for bad in ("Auth", "auth; DROP TABLE x", "", "1auth", "a" * 64):
        with pytest.raises(ValueError, match="schema"):
            checked_schema(bad)


def test_without_a_database_url_each_store_is_a_sqlite_file(tmp_path: Path) -> None:
    settings = Settings(_env_file=None, ihub_auth_db_path=tmp_path / "auth.sqlite")
    assert storage.database_url(settings) is None
    assert not storage.is_durable(settings)
    assert isinstance(storage.auth_store(settings), SqliteAuthStore)
    blank = Settings(_env_file=None, ihub_database_url=SecretStr("  "))
    assert storage.database_url(blank) is None


@needs_postgres
def test_with_a_database_url_the_stores_are_in_postgres() -> None:
    assert URL is not None
    settings = Settings(_env_file=None, ihub_database_url=SecretStr(URL))
    assert storage.is_durable(settings)
    assert isinstance(storage.auth_store(settings), PostgresAuthStore)
    assert isinstance(storage.workspace_store(settings), PostgresWorkspaceStore)
    assert isinstance(storage.reporting_store(settings), PostgresReportingStore)
