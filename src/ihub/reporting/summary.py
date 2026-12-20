"""The figures of a quarter, worked out from approved records (ADR-020, ADR-021).

Pure functions: the dashboard and every report export read the same figures, and the words
around them (headline figures, funding lines, the follow-up list) are written here once, so the
dashboard and the files cannot say different things. Only approved records are counted. An
activity reported by two departments is one activity in the school's total, and a department
that sent no staffing return is "not reported", never zero.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any

from ihub.reporting.models import Entry, EntryKind, Period, ReportSpan, Unit
from ihub.reporting.payloads import (
    ACADEMIC_RANKS,
    GrantOutcome,
    ProjectFunding,
    ProjectStatus,
    PublicationType,
)

NOT_REPORTED = "Not reported"

#: The kinds counted as research activity, in the order they are shown, with their labels.
ACTIVITY_LABELS = {
    EntryKind.PUBLICATION: "Publication",
    EntryKind.PROJECT: "Research project",
    EntryKind.GRANT: "Grant application",
    EntryKind.CONFERENCE: "Conference",
    EntryKind.COLLABORATION: "Collaboration",
    EntryKind.INNOVATION: "Innovation or patent",
    EntryKind.OUTREACH: "Community outreach",
}
ACTIVITY_KINDS = tuple(ACTIVITY_LABELS)
RANK_LABELS = {
    "professors": "Professors and associate professors",
    "senior_lecturers": "Senior lecturers",
    "lecturers_phd": "Lecturers with a PhD",
    "lecturers_without_phd": "Lecturers without a PhD",
}
PUBLICATION_LABELS = {
    PublicationType.JOURNAL_ARTICLE: "Journal article",
    PublicationType.CONFERENCE_PAPER: "Conference paper",
    PublicationType.BOOK: "Book",
    PublicationType.BOOK_CHAPTER: "Book chapter",
    PublicationType.THESIS: "Thesis",
    PublicationType.OTHER: "Other",
}
FUNDING_LABELS = {
    ProjectFunding.INTERNAL_COLLABORATIVE: "Internal collaborative",
    ProjectFunding.EXTERNAL_COLLABORATIVE: "External collaborative",
    ProjectFunding.SELF_GENERATED: "Self-generated",
}
STAGE_LABELS = {
    ProjectStatus.PROPOSED: "Proposed",
    ProjectStatus.ONGOING: "Ongoing",
    ProjectStatus.COMPLETED: "Completed",
    ProjectStatus.SUSPENDED: "Suspended",
}
_STAFF_OTHERS = ("technical_support", "postdocs", "phd_students", "masters_students")


@dataclass(frozen=True)
class Quarter:
    """What a report covers, a quarter or a whole year (ADR-035).

    The chosen departments' approved records for the span, and for the same span before it.
    """

    period: ReportSpan
    departments: Sequence[Unit]
    current: Sequence[Entry]
    previous: Sequence[Entry]
    waiting: int  # submitted and not yet approved


def last_day(period: ReportSpan) -> date:
    """The last day of a quarter or year."""
    return period.last_day()


def _as_dict(span: ReportSpan) -> dict[str, int]:
    """The span as the dashboard reads it: ``{"year": 2026, "quarter": 4}``.

    A year has no quarter.
    """
    return (
        {"year": span.year, "quarter": span.quarter}
        if isinstance(span, Period)
        else {"year": span.year}
    )


def quarter_name(period: dict[str, int]) -> str:
    """``{"year": 2026, "quarter": 4}`` -> ``Q4 2026``."""
    return f"Q{period['quarter']} {period['year']}"


def money(amount: dict[str, Any] | None) -> str:
    """``{"currency": "ZMW", "amount_minor": 5000050}`` -> ``ZMW 50,000.50``."""
    if not amount:
        return ""
    whole, cents = divmod(amount["amount_minor"], 100)
    return f"{amount['currency']} {whole:,}.{cents:02d}"


def totals(amounts: list[dict[str, Any]], empty: str = "–") -> str:
    return "; ".join(money(amount) for amount in amounts) or empty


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
        {
            "rank": rank,
            "label": RANK_LABELS[rank],
            "female": total(f"{rank}_female"),
            "male": total(f"{rank}_male"),
        }
        for rank in ACADEMIC_RANKS
    ]
    academic = sum(row["female"] + row["male"] for row in ranks)
    others = {field: total(field) for field in _STAFF_OTHERS}
    students = others["phd_students"] + others["masters_students"]
    return {
        "ranks": ranks,
        "academic": academic,
        "female": sum(row["female"] for row in ranks),
        "male": sum(row["male"] for row in ranks),
        **others,
        "students_per_academic": round(students / academic, 1) if academic else None,
    }


def money_totals(amounts: Iterable[dict[str, Any] | None]) -> list[dict[str, Any]]:
    """Amounts added up for each currency, in minor units. Nothing is converted."""
    found: Counter[str] = Counter()
    for amount in amounts:
        if amount:
            found[amount["currency"]] += amount["amount_minor"]
    return [{"currency": c, "amount_minor": found[c]} for c in sorted(found)]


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


def _funding_facts(found: dict[str, Any]) -> list[dict[str, str]]:
    """The funding card's lines. Money is listed for each currency, never added across them."""
    listed = lambda amounts: totals(amounts, "None recorded")  # noqa: E731
    rows = [
        ("Grant applications waiting for an answer", str(found["grants"]["submitted"])),
        ("Grants awarded", str(found["grants"]["awarded"])),
        ("Grants not awarded", str(found["grants"]["not_awarded"])),
        ("Amount awarded", listed(found["awarded"])),
        ("Total value of research projects", listed(found["project_value"])),
        ("School's share of that value", listed(found["school_share"])),
        ("Patents", str(found["patents"])),
    ]
    return [{"label": label, "value": value} for label, value in rows]


def _headline(figures: dict[str, Any]) -> list[dict[str, str]]:
    """The four figures at the top of the dashboard, and of every report."""
    activity = {row["kind"]: row for row in figures["activity"]}
    before = figures["previous"]

    def change(kind: EntryKind) -> str:
        row = activity[kind.value]
        if not before:
            return f"No earlier {figures['unit']}"
        step = row["current"] - row["previous"]
        return f"{'+' if step >= 0 else ''}{step} on {figures['previous_name']}"

    staffing, grants = figures["staffing"], figures["funding"]["grants"]
    if staffing:
        ratio = staffing["students_per_academic"]
        staff_note = (
            f"{staffing['departments_reporting']} of {len(figures['departments'])} "
            f"department(s) · {'–' if ratio is None else ratio} postgraduate students each"
        )
    else:
        staff_note = "No approved staffing return"
    rows = [
        ("Publications", str(activity["publication"]["current"]), change(EntryKind.PUBLICATION)),
        ("Research projects", str(activity["project"]["current"]), change(EntryKind.PROJECT)),
        (
            "Academic staff",
            str(staffing["academic"]) if staffing else NOT_REPORTED,
            staff_note,
        ),
        (
            "Grants awarded",
            str(grants["awarded"]),
            f"{grants['submitted']} application(s) waiting for an answer",
        ),
    ]
    return [{"label": label, "value": value, "note": note} for label, value, note in rows]


def _follow_up(figures: dict[str, Any]) -> list[str]:
    """The "Needs attention" list, word for word as the dashboard shows it."""
    attention, waiting = figures["attention"], figures["waiting"]
    pending = f"{waiting} submitted record(s) waiting for approval (not counted here)"
    return [
        *([pending] if waiting else []),
        *(
            f'Past its end date but still "ongoing": {p["title"]} '
            f"({p['department']}, ended {p['end_date']})"
            for p in attention["overdue_projects"]
        ),
        *(f"Nothing approved yet: {name}" for name in attention["nothing_approved"]),
        *(f"No staffing return: {name}" for name in attention["no_staffing"]),
    ]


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
            }
        )
    returns = [e.data for e in _of(quarter.current, EntryKind.STAFFING)]
    staffing = _staffing(returns)
    if staffing:
        staffing["departments_reporting"] = len(returns)
    projects = _of(current, EntryKind.PROJECT)
    publications = _of(current, EntryKind.PUBLICATION)
    types = Counter(e.data["publication_type"] for e in publications)
    stages = Counter((e.data["status"], e.data["funding"]) for e in projects)
    end = last_day(quarter.period).isoformat()
    before = quarter.period.previous()
    figures: dict[str, Any] = {
        "period": _as_dict(quarter.period),
        "previous": _as_dict(before) if before else None,
        "unit": quarter.period.unit,
        "period_name": quarter.period.name,
        "previous_name": before.name if before else None,
        "waiting": quarter.waiting,
        "activity": [
            {
                "kind": kind.value,
                "label": label,
                "current": len(_of(current, kind)),
                "previous": len(_of(previous, kind)),
            }
            for kind, label in ACTIVITY_LABELS.items()
        ],
        "publication_types": dict(types),
        "publications_by_type": [
            {"type": kind.value, "label": label, "count": types[kind.value]}
            for kind, label in PUBLICATION_LABELS.items()
        ],
        "project_status": dict(Counter(e.data["status"] for e in projects)),
        "project_funding": dict(Counter(e.data["funding"] for e in projects)),
        "projects_by_stage": {
            "stages": [{"key": s.value, "label": label} for s, label in STAGE_LABELS.items()],
            "funding": [
                {
                    "key": f.value,
                    "label": label,
                    "counts": [stages[(s.value, f.value)] for s in STAGE_LABELS],
                }
                for f, label in FUNDING_LABELS.items()
            ],
        },
        "staffing": staffing,
        "funding": funding(current),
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
            "nothing_approved": [d["name"] for d in departments if not d["records"]],
            "no_staffing": [d["name"] for d in departments if not d["staffing"]],
        },
    }
    figures["headline"] = _headline(figures)
    figures["funding_facts"] = _funding_facts(figures["funding"])
    figures["follow_up"] = _follow_up(figures)
    return figures
