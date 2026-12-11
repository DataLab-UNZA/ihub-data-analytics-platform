"""SQLite store for quarterly reporting (development and demonstrations, ADR-019).

The schema uses only types and constraints PostgreSQL also has: text ids, ISO 8601 timestamps
in UTC, integers, and a unique index that makes duplicate entries impossible even when two
people save at the same moment.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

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
    entry_id TEXT PRIMARY KEY,
    year INTEGER NOT NULL,
    quarter INTEGER NOT NULL CHECK (quarter BETWEEN 1 AND 4),
    school_id TEXT NOT NULL,
    department_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    author_id TEXT NOT NULL,
    data TEXT NOT NULL,
    dedupe_key TEXT,
    version INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    submitted_at TEXT,
    reviewed_at TEXT,
    reviewed_by TEXT,
    review_note TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS entries_no_duplicates
    ON entries (year, quarter, department_id, kind, dedupe_key) WHERE dedupe_key IS NOT NULL;
CREATE INDEX IF NOT EXISTS entries_by_department ON entries (department_id, year, quarter);
CREATE TABLE IF NOT EXISTS entry_contributors (
    entry_id TEXT NOT NULL REFERENCES entries (entry_id) ON DELETE CASCADE,
    user_id TEXT NOT NULL,
    PRIMARY KEY (entry_id, user_id)
);
CREATE TABLE IF NOT EXISTS assignments (
    user_id TEXT NOT NULL,
    unit_id TEXT NOT NULL,
    role TEXT NOT NULL,
    PRIMARY KEY (user_id, unit_id, role)
);
CREATE TABLE IF NOT EXISTS periods (
    school_id TEXT NOT NULL,
    year INTEGER NOT NULL,
    quarter INTEGER NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (school_id, year, quarter)
);
CREATE TABLE IF NOT EXISTS audit_log (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    occurred_at TEXT NOT NULL,
    actor_id TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id TEXT NOT NULL,
    before TEXT,
    after TEXT
);
CREATE TRIGGER IF NOT EXISTS audit_log_no_update BEFORE UPDATE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'the audit log cannot be changed'); END;
CREATE TRIGGER IF NOT EXISTS audit_log_no_delete BEFORE DELETE ON audit_log
    BEGIN SELECT RAISE(ABORT, 'the audit log cannot be changed'); END;
"""

_COLUMNS = (
    "entry_id, year, quarter, school_id, department_id, kind, status, author_id, data, "
    "dedupe_key, version, created_at, updated_at, submitted_at, reviewed_at, reviewed_by, "
    "review_note"
)


def _stamp(value: datetime | None) -> str | None:
    return value.astimezone(UTC).isoformat(timespec="microseconds") if value else None


def _time(value: str | None) -> datetime | None:
    return datetime.fromisoformat(value) if value else None


def _marks(count: int) -> str:
    return ", ".join("?" * count)


class SqliteReportingStore:
    """:class:`ihub.reporting.store.ReportingStore` in one SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self._transaction() as con:
            con.executescript(_SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """One connection, committed if the block succeeds and rolled back if it raises."""
        con = sqlite3.connect(self.path, timeout=10)
        try:
            con.execute("PRAGMA foreign_keys = ON")
            with con:
                yield con
        finally:
            con.close()

    @staticmethod
    def _record(con: sqlite3.Connection, event: AuditEvent) -> None:
        con.execute(
            "INSERT INTO audit_log (occurred_at, actor_id, action, entity_type, entity_id, "
            "before, after) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                _stamp(event.occurred_at),
                event.actor_id,
                event.action,
                event.entity_type,
                event.entity_id,
                None if event.before is None else json.dumps(event.before),
                None if event.after is None else json.dumps(event.after),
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
            json.dumps(entry.data),
            entry.dedupe_key,
            entry.version,
            _stamp(entry.created_at),
            _stamp(entry.updated_at),
            _stamp(entry.submitted_at),
            _stamp(entry.reviewed_at),
            entry.reviewed_by,
            entry.review_note,
        )

    def _entries(self, con: sqlite3.Connection, where: str, params: list[Any]) -> list[Entry]:
        # Rows of a kind no longer collected (equipment, ADR-021) stay in the file, unread, so
        # nothing is deleted behind the audit log's back.
        known = [kind.value for kind in EntryKind]
        rows = con.execute(
            f"SELECT {_COLUMNS} FROM entries WHERE ({where}) "  # noqa: S608 - fixed clauses
            f"AND kind IN ({_marks(len(known))}) ORDER BY updated_at DESC, entry_id",
            [*params, *known],
        ).fetchall()
        linked: dict[str, set[str]] = {}
        ids = [row[0] for row in rows]
        for start in range(0, len(ids), 500):
            chunk = ids[start : start + 500]
            for entry_id, user_id in con.execute(
                "SELECT entry_id, user_id FROM entry_contributors "  # noqa: S608
                f"WHERE entry_id IN ({_marks(len(chunk))})",
                chunk,
            ):
                linked.setdefault(entry_id, set()).add(user_id)
        return [
            Entry(
                entry_id=r[0],
                period=Period(r[1], r[2]),
                school_id=r[3],
                department_id=r[4],
                kind=EntryKind(r[5]),
                status=EntryStatus(r[6]),
                author_id=r[7],
                data=json.loads(r[8]),
                dedupe_key=r[9],
                version=r[10],
                created_at=datetime.fromisoformat(r[11]),
                updated_at=datetime.fromisoformat(r[12]),
                submitted_at=_time(r[13]),
                reviewed_at=_time(r[14]),
                reviewed_by=r[15],
                review_note=r[16],
                contributors=frozenset(linked.get(r[0], ())),
            )
            for r in rows
        ]

    def get_entry(self, entry_id: str) -> Entry | None:
        with self._transaction() as con:
            found = self._entries(con, "entry_id = ?", [entry_id])
        return found[0] if found else None

    def find_duplicate(
        self, period: Period, department_id: str, kind: str, dedupe_key: str
    ) -> Entry | None:
        with self._transaction() as con:
            found = self._entries(
                con,
                "year = ? AND quarter = ? AND department_id = ? AND kind = ? AND dedupe_key = ?",
                [period.year, period.quarter, department_id, kind, dedupe_key],
            )
        return found[0] if found else None

    def list_entries(self, query: EntryQuery) -> list[Entry]:
        visible: list[str] = []
        params: list[Any] = []
        if query.mine_of is not None:
            visible.append(
                "(author_id = ? OR entry_id IN "
                "(SELECT entry_id FROM entry_contributors WHERE user_id = ?))"
            )
            params += [query.mine_of, query.mine_of]
        for column, values in (("department_id", query.departments), ("school_id", query.schools)):
            if values:
                visible.append(f"({column} IN ({_marks(len(values))}) AND status <> 'draft')")
                params += sorted(values)
        if query.everything:
            visible.append("status <> 'draft'")
        if not visible:
            return []
        clauses = [f"({' OR '.join(visible)})"]
        if query.period is not None:
            clauses.append("year = ? AND quarter = ?")
            params += [query.period.year, query.period.quarter]
        if query.status is not None:
            clauses.append("status = ?")
            params.append(query.status.value)
        if query.department_id is not None:
            clauses.append("department_id = ?")
            params.append(query.department_id)
        with self._transaction() as con:
            return self._entries(con, " AND ".join(clauses), params)

    def add_entry(self, entry: Entry, event: AuditEvent) -> None:
        try:
            with self._transaction() as con:
                con.execute(
                    f"INSERT INTO entries ({_COLUMNS}) VALUES ({_marks(17)})",  # noqa: S608
                    self._values(entry),
                )
                self._record(con, event)
        except sqlite3.IntegrityError as error:
            raise DuplicateEntryError from error

    def update_entry(self, entry: Entry, expected_version: int, event: AuditEvent) -> bool:
        columns = [name.strip() for name in _COLUMNS.split(",")]
        assignments = ", ".join(f"{name} = ?" for name in columns)
        try:
            with self._transaction() as con:
                changed = con.execute(
                    f"UPDATE entries SET {assignments} "  # noqa: S608 - fixed column names
                    "WHERE entry_id = ? AND version = ?",
                    (*self._values(entry), entry.entry_id, expected_version),
                ).rowcount
                if changed:
                    self._record(con, event)
        except sqlite3.IntegrityError as error:
            raise DuplicateEntryError from error
        return bool(changed)

    def delete_entry(self, entry_id: str, expected_version: int, event: AuditEvent) -> bool:
        with self._transaction() as con:
            changed = con.execute(
                "DELETE FROM entries WHERE entry_id = ? AND version = ?",
                (entry_id, expected_version),
            ).rowcount
            if changed:
                self._record(con, event)
        return bool(changed)

    def add_contributor(self, entry_id: str, user_id: str, event: AuditEvent) -> None:
        with self._transaction() as con:
            added = con.execute(
                "INSERT OR IGNORE INTO entry_contributors (entry_id, user_id) VALUES (?, ?)",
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
        return [Assignment(user, unit, UnitRole(role)) for user, unit, role in rows]

    def assignments_of(self, user_id: str) -> list[Assignment]:
        return self._assignments("WHERE user_id = ?", (user_id,))

    def all_assignments(self) -> list[Assignment]:
        return self._assignments("", ())

    def add_assignment(self, assignment: Assignment, event: AuditEvent) -> bool:
        with self._transaction() as con:
            added = con.execute(
                "INSERT OR IGNORE INTO assignments (user_id, unit_id, role) VALUES (?, ?, ?)",
                (assignment.user_id, assignment.unit_id, assignment.role.value),
            ).rowcount
            if added:
                self._record(con, event)
        return bool(added)

    def remove_assignment(self, assignment: Assignment, event: AuditEvent) -> bool:
        with self._transaction() as con:
            removed = con.execute(
                "DELETE FROM assignments WHERE user_id = ? AND unit_id = ? AND role = ?",
                (assignment.user_id, assignment.unit_id, assignment.role.value),
            ).rowcount
            if removed:
                self._record(con, event)
        return bool(removed)

    # periods ------------------------------------------------------------

    def period_status(self, school_id: str, period: Period) -> PeriodStatus:
        with self._transaction() as con:
            row = con.execute(
                "SELECT status FROM periods WHERE school_id = ? AND year = ? AND quarter = ?",
                (school_id, period.year, period.quarter),
            ).fetchone()
        return PeriodStatus(row[0]) if row else PeriodStatus.OPEN

    def set_period_status(
        self, school_id: str, period: Period, status: PeriodStatus, event: AuditEvent
    ) -> None:
        with self._transaction() as con:
            con.execute(
                "INSERT INTO periods (school_id, year, quarter, status) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (school_id, year, quarter) DO UPDATE SET status = excluded.status",
                (school_id, period.year, period.quarter, status.value),
            )
            self._record(con, event)

    # audit ------------------------------------------------------------

    def record(self, event: AuditEvent) -> None:
        with self._transaction() as con:
            self._record(con, event)

    def events(self, entity_id: str | None = None, limit: int = 200) -> list[AuditEvent]:
        where, params = ("WHERE entity_id = ?", [entity_id]) if entity_id else ("", [])
        with self._transaction() as con:
            rows = con.execute(
                "SELECT occurred_at, actor_id, action, entity_type, entity_id, before, after "
                f"FROM audit_log {where} ORDER BY event_id DESC LIMIT ?",  # noqa: S608
                [*params, limit],
            ).fetchall()
        return [
            AuditEvent(
                occurred_at=datetime.fromisoformat(r[0]),
                actor_id=r[1],
                action=r[2],
                entity_type=r[3],
                entity_id=r[4],
                before=None if r[5] is None else json.loads(r[5]),
                after=None if r[6] is None else json.loads(r[6]),
            )
            for r in rows
        ]
