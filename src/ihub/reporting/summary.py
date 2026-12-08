"""The figures of a quarter, worked out from approved records (ADR-020).

Pure functions: the dashboard and the report export read the same figures. Only approved
records are counted. An activity reported by two departments is one activity in the school's
total, and a department that sent no staffing return is "not reported", never zero.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from ihub.reporting.models import Entry, EntryKind, Period, Unit
from ihub.reporting.payloads import ACADEMIC_RANKS, EquipmentStatus, GrantOutcome

#: The kinds counted as research activity, in the order they are shown.
ACTIVITY_KINDS = (
    EntryKind.PUBLICATION,
    EntryKind.PROJECT,
    EntryKind.GRANT,
    EntryKind.CONFERENCE,
    EntryKind.COLLABORATION,
    EntryKind.INNOVATION,
    EntryKind.OUTREACH,
)
_STAFF_OTHERS = ("technical_support", "postdocs", "phd_students", "masters_students")


@dataclass(frozen=True)
class Quarter:
    """What a report covers: the chosen departments' approved records for two quarters."""

    period: Period
    departments: Sequence[Unit]
    current: Sequence[Entry]
    previous: Sequence[Entry]
    waiting: int  # submitted and not yet approved


def last_day(period: Period) -> date:
    year, month = period.year, period.quarter * 3 + 1
    first_of_next = date(year + 1, 1, 1) if month > 12 else date(year, month, 1)
    return first_of_next - timedelta(days=1)


def distinct(entries: Iterable[Entry]) -> list[Entry]:
    """One entry for each activity, so a school total counts a shared activity once."""
    found: dict[tuple[str, str], Entry] = {}
    for entry in entries:
        found.setdefault((entry.kind, entry.dedupe_key or entry.entry_id), entry)
    return list(found.values())


def _of(entries: Iterable[Entry], kind: EntryKind) -> list[Entry]:
    return [entry for entry in entries if entry.kind is kind]


def _staffing(returns: Sequence[dict[str, Any]]) -> dict[str, Any] | None:
    """The added-up staffing returns, or None when there is none."""
    if not returns:
        return None
    total = lambda field: sum(data[field] for data in returns)  # noqa: E731
    ranks = [
        {"rank": rank, "female": total(f"{rank}_female"), "male": total(f"{rank}_male")}
        for rank in ACADEMIC_RANKS
    ]
    academic = sum(row["female"] + row["male"] for row in ranks)
    others = {field: total(field) for field in _STAFF_OTHERS}
    students = others["phd_students"] + others["masters_students"]
    return {
        "ranks": ranks,
        "academic": academic,
        "female": sum(row["female"] for row in ranks),
        **others,
        "students_per_academic": round(students / academic, 1) if academic else None,
    }


def _equipment(entries: Iterable[Entry]) -> dict[str, int]:
    counts: Counter[str] = Counter()
    for entry in _of(entries, EntryKind.EQUIPMENT):
        counts[entry.data["status"]] += entry.data["quantity"]
    return {status.value: counts[status.value] for status in EquipmentStatus}


def money_totals(amounts: Iterable[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Amounts added up for each currency, in minor units. Nothing is converted."""
    totals: Counter[str] = Counter()
    for amount in amounts:
        if amount:
            totals[amount["currency"]] += amount["amount_minor"]
    return [{"currency": c, "amount_minor": totals[c]} for c in sorted(totals)]


def patents(entries: Iterable[Entry]) -> list[Entry]:
    return [e for e in _of(entries, EntryKind.INNOVATION) if e.data["innovation_type"] == "patent"]


def funding(entries: Sequence[Entry]) -> dict[str, Any]:
    """Grant applications by outcome, the amounts awarded and the value of projects."""
    grants = _of(entries, EntryKind.GRANT)
    projects = _of(entries, EntryKind.PROJECT)
    outcomes = Counter(e.data["outcome"] for e in grants)
    awarded = [e.data.get("amount") for e in grants if e.data["outcome"] == GrantOutcome.AWARDED]
    return {
        "grants": {outcome.value: outcomes[outcome.value] for outcome in GrantOutcome},
        "awarded": money_totals(awarded),
        "project_value": money_totals(e.data.get("total_value") for e in projects),
        "school_share": money_totals(e.data.get("school_allocation") for e in projects),
        "patents": len(patents(entries)),
    }


def summarise(quarter: Quarter) -> dict[str, Any]:
    """The dashboard's figures, ready to send as JSON."""
    names = {unit.unit_id: unit.name for unit in quarter.departments}
    current, previous = distinct(quarter.current), distinct(quarter.previous)
    departments = []
    for unit in quarter.departments:
        mine = [e for e in quarter.current if e.department_id == unit.unit_id]
        staffing = _staffing([e.data for e in _of(mine, EntryKind.STAFFING)])
        departments.append(
            {
                "unit_id": unit.unit_id,
                "name": unit.name,
                "records": len(mine),
                "counts": {kind.value: len(_of(mine, kind)) for kind in ACTIVITY_KINDS},
                "staffing": staffing,
                "equipment": _equipment(mine),
            }
        )
    returns = [e.data for e in _of(quarter.current, EntryKind.STAFFING)]
    staffing = _staffing(returns)
    if staffing:
        staffing["departments_reporting"] = len(returns)
    projects = _of(current, EntryKind.PROJECT)
    publications = _of(current, EntryKind.PUBLICATION)
    end = last_day(quarter.period).isoformat()
    before = quarter.period.previous()
    return {
        "period": {"year": quarter.period.year, "quarter": quarter.period.quarter},
        "previous": {"year": before.year, "quarter": before.quarter} if before else None,
        "waiting": quarter.waiting,
        "activity": [
            {
                "kind": kind.value,
                "current": len(_of(current, kind)),
                "previous": len(_of(previous, kind)),
            }
            for kind in ACTIVITY_KINDS
        ],
        "publication_types": dict(Counter(e.data["publication_type"] for e in publications)),
        "project_status": dict(Counter(e.data["status"] for e in projects)),
        "project_funding": dict(Counter(e.data["funding"] for e in projects)),
        "staffing": staffing,
        "funding": funding(current),
        "equipment": _equipment(quarter.current),
        "departments": departments,
        "attention": {
            "overdue_projects": [
                {
                    "title": e.data["title"],
                    "department": names.get(e.department_id, ""),
                    "end_date": e.data["end_date"],
                }
                for e in _of(quarter.current, EntryKind.PROJECT)
                if e.data["status"] == "ongoing" and (e.data.get("end_date") or end) < end
            ],
            "equipment_down": [
                {
                    "name": e.data["name"],
                    "department": names.get(e.department_id, ""),
                    "quantity": e.data["quantity"],
                    "status": e.data["status"],
                }
                for e in _of(quarter.current, EntryKind.EQUIPMENT)
                if e.data["status"] != EquipmentStatus.FUNCTIONAL and e.data["quantity"]
            ],
            "nothing_approved": [d["name"] for d in departments if not d["records"]],
            "no_staffing": [d["name"] for d in departments if not d["staffing"]],
        },
    }
