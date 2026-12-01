"""The storage interface for quarterly reporting.

The service depends only on this protocol, so PostgreSQL can replace SQLite by writing one more
class (ADR-019). Every write takes the audit event that records it, and an implementation must
save both in one transaction: a change without its audit record must be impossible.
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from typing import Protocol

from ihub.reporting.models import Assignment, AuditEvent, Entry, EntryStatus, Period, PeriodStatus


class DuplicateEntryError(Exception):
    """The store already holds an entry with this department, quarter, kind and key."""


@dataclass(frozen=True)
class EntryQuery:
    """Which entries to list. An entry matches when it passes every filter that is set.

    Visibility is expressed as a union: the entries the person wrote or joined (``mine_of``),
    plus the non-draft entries of the departments and schools they review. ``everything``
    (non-draft) is for university-wide readers. With none of these, nothing is returned.
    """

    mine_of: str | None = None
    departments: Collection[str] = ()
    schools: Collection[str] = ()
    everything: bool = False
    period: Period | None = None
    status: EntryStatus | None = None
    department_id: str | None = None


class ReportingStore(Protocol):
    # entries ------------------------------------------------------------
    def get_entry(self, entry_id: str) -> Entry | None: ...

    def find_duplicate(
        self, period: Period, department_id: str, kind: str, dedupe_key: str
    ) -> Entry | None: ...

    def list_entries(self, query: EntryQuery) -> list[Entry]: ...

    def add_entry(self, entry: Entry, event: AuditEvent) -> None:
        """Insert a new entry; raise :class:`DuplicateEntryError` if its key is taken."""
        ...

    def update_entry(self, entry: Entry, expected_version: int, event: AuditEvent) -> bool:
        """Save ``entry`` if the stored version is ``expected_version``; False if it moved on."""
        ...

    def delete_entry(self, entry_id: str, expected_version: int, event: AuditEvent) -> bool: ...

    def add_contributor(self, entry_id: str, user_id: str, event: AuditEvent) -> None: ...

    # assignments ------------------------------------------------------------
    def assignments_of(self, user_id: str) -> list[Assignment]: ...

    def all_assignments(self) -> list[Assignment]: ...

    def add_assignment(self, assignment: Assignment, event: AuditEvent) -> bool:
        """False when the person already has that role in that unit."""
        ...

    def remove_assignment(self, assignment: Assignment, event: AuditEvent) -> bool: ...

    # periods ------------------------------------------------------------
    def period_status(self, school_id: str, period: Period) -> PeriodStatus: ...

    def set_period_status(
        self, school_id: str, period: Period, status: PeriodStatus, event: AuditEvent
    ) -> None: ...

    # audit ------------------------------------------------------------
    def record(self, event: AuditEvent) -> None:
        """Note an action that changes no record, such as an export."""
        ...

    def events(self, entity_id: str | None = None, limit: int = 200) -> list[AuditEvent]:
        """The newest events first."""
        ...
