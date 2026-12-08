"""The records quarterly reporting keeps."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any


class EntryKind(StrEnum):
    """What a department reports."""

    PUBLICATION = "publication"
    PROJECT = "project"
    GRANT = "grant"
    CONFERENCE = "conference"
    COLLABORATION = "collaboration"
    INNOVATION = "innovation"
    OUTREACH = "outreach"
    PLAN = "plan"
    STAFFING = "staffing"
    EQUIPMENT = "equipment"


#: Kinds only a head of department may enter, change or copy (ADR-020).
HEAD_ONLY = frozenset({EntryKind.STAFFING})
#: Kinds that describe a standing state, so can be copied into the next quarter.
CARRIED_FORWARD = frozenset({EntryKind.STAFFING, EntryKind.EQUIPMENT})


class EntryStatus(StrEnum):
    """Where an entry is in the approval workflow."""

    DRAFT = "draft"
    SUBMITTED = "submitted"
    APPROVED = "approved"
    RETURNED = "returned"  # sent back to the author with a note


#: The statuses in which the author may still change or submit an entry.
EDITABLE = frozenset({EntryStatus.DRAFT, EntryStatus.RETURNED})


class UnitRole(StrEnum):
    """What a person does in a department or school, for reporting."""

    CONTRIBUTOR = "contributor"  # academic staff of a department: enters activities
    HEAD = "head"  # head or research coordinator of a department: reviews its entries
    DEAN = "dean"  # dean or assistant dean (research) of a school: reviews and locks


class PeriodStatus(StrEnum):
    OPEN = "open"
    LOCKED = "locked"


@dataclass(frozen=True, order=True)
class Period:
    """A reporting quarter."""

    year: int
    quarter: int

    def __post_init__(self) -> None:
        if not 2020 <= self.year <= 2100:
            raise ValueError("The year must be between 2020 and 2100.")
        if self.quarter not in (1, 2, 3, 4):
            raise ValueError("The quarter must be 1, 2, 3 or 4.")

    def previous(self) -> Period | None:
        """The quarter before this one, or None before reporting could begin."""
        if self.quarter > 1:
            return Period(self.year, self.quarter - 1)
        return Period(self.year - 1, 4) if self.year > 2020 else None


@dataclass(frozen=True)
class Unit:
    """A department or school that can report."""

    unit_id: str
    name: str
    kind: str  # "department" or "school"
    school_id: str


@dataclass(frozen=True)
class Assignment:
    """A person's role in a unit. A head or contributor belongs to a department."""

    user_id: str
    unit_id: str
    role: UnitRole


@dataclass(frozen=True)
class Entry:
    """One reported activity in one quarter."""

    entry_id: str
    period: Period
    school_id: str
    department_id: str
    kind: EntryKind
    status: EntryStatus
    author_id: str
    data: dict[str, Any]
    created_at: datetime
    updated_at: datetime
    version: int = 1
    #: Identifies the same activity entered twice in a department's quarter, or None.
    dedupe_key: str | None = None
    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    reviewed_by: str | None = None
    review_note: str | None = None
    #: Colleagues who linked themselves to this entry (co-authors, co-investigators).
    contributors: frozenset[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class AuditEvent:
    """An append-only record of a change: who did what, with the values before and after."""

    occurred_at: datetime
    actor_id: str
    action: str
    entity_type: str
    entity_id: str
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
