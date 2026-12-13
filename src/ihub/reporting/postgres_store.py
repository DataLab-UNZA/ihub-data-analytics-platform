"""PostgreSQL store for quarterly reporting (ADR-019, ADR-024).

It mirrors :mod:`ihub.reporting.sqlite_store` in the ``reporting`` schema: ``jsonb`` for
entry data and audit snapshots, ``timestamptz`` for times, a partial unique index that makes
duplicate entries impossible even when two people save at the same moment, and triggers
that refuse any change to the audit log.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import psycopg
from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ihub.db.postgres import checked_schema, ensure_schema, transaction
from ihub.reporting.models import (
    Assignment,
    AuditEvent,
    Entry,
    EntryKind,
    EntryStatus,
    Period,
    PeriodStatus,
    UnitRole,
)
from ihub.reporting.store import DuplicateEntryError, EntryQuery

_SCHEMA = """
CREATE TABLE IF NOT EXISTS entries (
    entry_id text PRIMARY KEY,
    year integer NOT NULL,
    quarter integer NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    school_id text NOT NULL,
    department_id text NOT NULL,
    kind text NOT NULL,
    status text NOT NULL,
    author_id text NOT NULL,
    data jsonb NOT NULL,
    dedupe_key text,
    version integer NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL,
    submitted_at timestamptz,
    reviewed_at timestamptz,
    reviewed_by text,
    review_note text
);
CREATE UNIQUE INDEX IF NOT EXISTS entries_no_duplicates
    ON entries (year, quarter, department_id, kind, dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS entries_by_department ON entries (department_id, year, quarter);
CREATE TABLE IF NOT EXISTS entry_contributors (
    entry_id text NOT NULL REFERENCES entries (entry_id) ON DELETE CASCADE,
    user_id text NOT NULL,
    PRIMARY KEY (entry_id, user_id)
);
CREATE TABLE IF NOT EXISTS assignments (
    user_id text NOT NULL,
    unit_id text NOT NULL,
    role text NOT NULL,
    PRIMARY KEY (user_id, unit_id, role)
);
CREATE TABLE IF NOT EXISTS periods (
    school_id text NOT NULL,
    year integer NOT NULL,
    quarter integer NOT NULL,
    status text NOT NULL,
    PRIMARY KEY (school_id, year, quarter)
);
CREATE TABLE IF NOT EXISTS audit_log (
    event_id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    occurred_at timestamptz NOT NULL,
    actor_id text NOT NULL,
    action text NOT NULL,
    entity_type text NOT NULL,
    entity_id text NOT NULL,
    before jsonb,
    after jsonb
);
CREATE OR REPLACE FUNCTION audit_log_is_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'the audit log cannot be changed';
END;
$$;
CREATE OR REPLACE TRIGGER audit_log_no_change BEFORE UPDATE OR DELETE ON audit_log
    FOR EACH ROW EXECUTE FUNCTION audit_log_is_append_only();
CREATE OR REPLACE TRIGGER audit_log_no_truncate BEFORE TRUNCATE ON audit_log
    FOR EACH STATEMENT EXECUTE FUNCTION audit_log_is_append_only();
"""

_COLUMNS = (
    "entry_id",
    "year",
    "quarter",
    "school_id",
    "department_id",
    "kind",
    "status",
    "author_id",
    "data",
    "dedupe_key",
    "version",
    "created_at",
    "updated_at",
    "submitted_at",
    "reviewed_at",
    "reviewed_by",
    "review_note",
)
_SELECT = ", ".join(_COLUMNS)


def _json(value: Any) -> Jsonb | None:
    return None if value is None else Jsonb(value)


class PostgresReportingStore:
    """:class:`ihub.reporting.store.ReportingStore` in one PostgreSQL schema."""

    def __init__(self, pool: ConnectionPool, schema: str = "reporting") -> None:
        self._schema = checked_schema(schema)
        self._pool = pool
        ensure_schema(pool, self._schema, _SCHEMA)

    def _transaction(self):  # noqa: ANN202 - a context manager of a connection
        return transaction(self._pool, self._schema)

    @staticmethod
    def _record(con: psycopg.Connection, event: AuditEvent) -> None:
        con.execute(
            "INSERT INTO audit_log (occurred_at, actor_id, action, entity_type, entity_id, "
            "before, after) VALUES (%s, %s, %s, %s, %s, %s, %s)",
            (
                event.occurred_at,
                event.actor_id,
                event.action,
                event.entity_type,
                event.entity_id,
                _json(event.before),
                _json(event.after),
            ),
        )

    # entries ------------------------------------------------------------

    @staticmethod
    def _values(entry: Entry) -> tuple[Any, ...]:
        return (
            entry.entry_id,
            entry.period.year,
            entry.period.quarter,
            entry.school_id,
            entry.department_id,
            entry.kind.value,
            entry.status.value,
            entry.author_id,
            Jsonb(entry.data),
            entry.dedupe_key,
            entry.version,
            entry.created_at,
            entry.updated_at,
            entry.submitted_at,
            entry.reviewed_at,
            entry.reviewed_by,
            entry.review_note,
        )

    def _entries(self, con: psycopg.Connection, where: str, params: Sequence[Any]) -> list[Entry]:
        # Rows of a kind no longer collected (equipment, ADR-021) stay in the table, unread,
        # so nothing is deleted behind the audit log's back.
        known = [kind.value for kind in EntryKind]
        rows = con.execute(
            f"SELECT {_SELECT} FROM entries WHERE ({where}) "  # noqa: S608 - fixed clauses
            "AND kind = ANY(%s) ORDER BY updated_at DESC, entry_id",
            [*params, known],
        ).fetchall()
        ids = [row["entry_id"] for row in rows]  # type: ignore[index]
        linked: dict[str, set[str]] = {}
        if ids:
            for link in con.execute(
                "SELECT entry_id, user_id FROM entry_contributors WHERE entry_id = ANY(%s)",
                (ids,),
            ):
                linked.setdefault(link["entry_id"], set()).add(link["user_id"])  # type: ignore[index]
        return [
            Entry(
                entry_id=r["entry_id"],
                period=Period(r["year"], r["quarter"]),
                school_id=r["school_id"],
                department_id=r["department_id"],
                kind=EntryKind(r["kind"]),
                status=EntryStatus(r["status"]),
                author_id=r["author_id"],
                data=r["data"],
                dedupe_key=r["dedupe_key"],
                version=r["version"],
                created_at=r["created_at"],
                updated_at=r["updated_at"],
                submitted_at=r["submitted_at"],
                reviewed_at=r["reviewed_at"],
                reviewed_by=r["reviewed_by"],
                review_note=r["review_note"],
                contributors=frozenset(linked.get(r["entry_id"], ())),
            )
            for r in rows  # type: ignore[index]
        ]

    def get_entry(self, entry_id: str) -> Entry | None:
        with self._transaction() as con:
            found = self._entries(con, "entry_id = %s", [entry_id])
        return found[0] if found else None

    def find_duplicate(
        self, period: Period, department_id: str, kind: str, dedupe_key: str
    ) -> Entry | None:
        with self._transaction() as con:
            found = self._entries(
                con,
                "year = %s AND quarter = %s AND department_id = %s AND kind = %s "
                "AND dedupe_key = %s",
                [period.year, period.quarter, department_id, kind, dedupe_key],
            )
        return found[0] if found else None

    def list_entries(self, query: EntryQuery) -> list[Entry]:
        visible: list[str] = []
        params: list[Any] = []
        if query.mine_of is not None:
            visible.append(
                "(author_id = %s OR entry_id IN "
                "(SELECT entry_id FROM entry_contributors WHERE user_id = %s))"
            )
            params += [query.mine_of, query.mine_of]
        for column, values in (("department_id", query.departments), ("school_id", query.schools)):
            if values:
                visible.append(f"({column} = ANY(%s) AND status <> 'draft')")
                params.append(sorted(values))
        if query.everything:
            visible.append("status <> 'draft'")
        if not visible:
            return []
        clauses = [f"({' OR '.join(visible)})"]
        if query.period is not None:
            clauses.append("year = %s AND quarter = %s")
            params += [query.period.year, query.period.quarter]
        if query.status is not None:
            clauses.append("status = %s")
            params.append(query.status.value)
        if query.department_id is not None:
            clauses.append("department_id = %s")
            params.append(query.department_id)
        with self._transaction() as con:
            return self._entries(con, " AND ".join(clauses), params)

    def add_entry(self, entry: Entry, event: AuditEvent) -> None:
        marks = ", ".join(["%s"] * len(_COLUMNS))
        try:
            with self._transaction() as con:
                con.execute(
                    f"INSERT INTO entries ({_SELECT}) VALUES ({marks})",  # noqa: S608
                    self._values(entry),
                )
                self._record(con, event)
        except psycopg.errors.UniqueViolation as error:
            raise DuplicateEntryError from error

    def update_entry(self, entry: Entry, expected_version: int, event: AuditEvent) -> bool:
        assignments = ", ".join(f"{name} = %s" for name in _COLUMNS)
        try:
            with self._transaction() as con:
                changed = con.execute(
                    f"UPDATE entries SET {assignments} "  # noqa: S608 - fixed column names
                    "WHERE entry_id = %s AND version = %s",
                    (*self._values(entry), entry.entry_id, expected_version),
                ).rowcount
                if changed:
                    self._record(con, event)
        except psycopg.errors.UniqueViolation as error:
            raise DuplicateEntryError from error
        return bool(changed)

    def delete_entry(self, entry_id: str, expected_version: int, event: AuditEvent) -> bool:
        with self._transaction() as con:
            changed = con.execute(
                "DELETE FROM entries WHERE entry_id = %s AND version = %s",
                (entry_id, expected_version),
            ).rowcount
            if changed:
                self._record(con, event)
        return bool(changed)

    def add_contributor(self, entry_id: str, user_id: str, event: AuditEvent) -> None:
        with self._transaction() as con:
            added = con.execute(
                "INSERT INTO entry_contributors (entry_id, user_id) VALUES (%s, %s) "
                "ON CONFLICT DO NOTHING",
                (entry_id, user_id),
            ).rowcount
            if added:
                self._record(con, event)

    # assignments ------------------------------------------------------------

    def _assignments(self, where: str, params: tuple[Any, ...]) -> list[Assignment]:
        with self._transaction() as con:
            rows = con.execute(
                f"SELECT user_id, unit_id, role FROM assignments {where} "  # noqa: S608
                "ORDER BY user_id, unit_id, role",
                params,
            ).fetchall()
        return [
            Assignment(row["user_id"], row["unit_id"], UnitRole(row["role"]))  # type: ignore[index]
            for row in rows
        ]

    def assignments_of(self, user_id: str) -> list[Assignment]:
        return self._assignments("WHERE user_id = %s", (user_id,))

    def all_assignments(self) -> list[Assignment]:
        return self._assignments("", ())

    def add_assignment(self, assignment: Assignment, event: AuditEvent) -> bool:
        with self._transaction() as con:
            added = con.execute(
                "INSERT INTO assignments (user_id, unit_id, role) VALUES (%s, %s, %s) "
                "ON CONFLICT DO NOTHING",
                (assignment.user_id, assignment.unit_id, assignment.role.value),
            ).rowcount
            if added:
                self._record(con, event)
        return bool(added)

    def remove_assignment(self, assignment: Assignment, event: AuditEvent) -> bool:
        with self._transaction() as con:
            removed = con.execute(
                "DELETE FROM assignments WHERE user_id = %s AND unit_id = %s AND role = %s",
                (assignment.user_id, assignment.unit_id, assignment.role.value),
            ).rowcount
            if removed:
                self._record(con, event)
        return bool(removed)

    # periods ------------------------------------------------------------

    def period_status(self, school_id: str, period: Period) -> PeriodStatus:
        with self._transaction() as con:
            row = con.execute(
                "SELECT status FROM periods WHERE school_id = %s AND year = %s AND quarter = %s",
                (school_id, period.year, period.quarter),
            ).fetchone()
        return PeriodStatus(row["status"]) if row else PeriodStatus.OPEN  # type: ignore[index]

    def set_period_status(
        self, school_id: str, period: Period, status: PeriodStatus, event: AuditEvent
    ) -> None:
        with self._transaction() as con:
            con.execute(
                "INSERT INTO periods (school_id, year, quarter, status) "
                "VALUES (%s, %s, %s, %s) ON CONFLICT (school_id, year, quarter) "
                "DO UPDATE SET status = excluded.status",
                (school_id, period.year, period.quarter, status.value),
            )
            self._record(con, event)

    # audit ------------------------------------------------------------

    def record(self, event: AuditEvent) -> None:
        with self._transaction() as con:
            self._record(con, event)

    def events(self, entity_id: str | None = None, limit: int = 200) -> list[AuditEvent]:
        where, params = ("WHERE entity_id = %s", [entity_id]) if entity_id else ("", [])
        with self._transaction() as con:
            rows = con.execute(
                "SELECT occurred_at, actor_id, action, entity_type, entity_id, before, after "
                f"FROM audit_log {where} ORDER BY event_id DESC LIMIT %s",  # noqa: S608
                [*params, limit],
            ).fetchall()
        return [
            AuditEvent(
                occurred_at=r["occurred_at"],
                actor_id=r["actor_id"],
                action=r["action"],
                entity_type=r["entity_type"],
                entity_id=r["entity_id"],
                before=r["before"],
                after=r["after"],
            )
            for r in rows  # type: ignore[index]
        ]
