"""The content of a quarterly report, independent of the file it is written to (ADR-020).

The Word report follows the parts of the university's quarterly research form (A to J) and
the slides follow the school's presentation to the Research Board. Both are built from the
same approved records. Amounts stay in the currency entered; none are converted.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from typing import Any

from ihub.reporting.models import Entry, EntryKind, Unit
from ihub.reporting.payloads import ACADEMIC_RANKS
from ihub.reporting.summary import Quarter, funding, summarise

NOT_REPORTED = "Not reported"
NONE = "NONE"  # as the form writes an empty part
_FUNDING = {
    "internal_collaborative": "Internal collaborative",
    "external_collaborative": "External collaborative",
    "self_generated": "Self-generated",
}
_STAFF_COLUMNS = tuple(f"{rank}_{sex}" for rank in ACADEMIC_RANKS for sex in ("female", "male"))
_STAFF_COLUMNS += ("technical_support", "postdocs", "phd_students", "masters_students")
_STAFF_HEADINGS = (
    "Prof (F)",
    "Prof (M)",
    "Senior lect. (F)",
    "Senior lect. (M)",
    "Lect. PhD (F)",
    "Lect. PhD (M)",
    "Lect. no PhD (F)",
    "Lect. no PhD (M)",
    "Technical",
    "Post docs",
    "PhD students",
    "Master's students",
)


def clean(value: object) -> str:
    """Text that is safe inside an Office document: no control or unassigned characters."""
    text = "" if value is None else str(value)
    return "".join(c for c in text if c == "\n" or not unicodedata.category(c).startswith("C"))


def words(value: str) -> str:
    """``needs_repair`` -> ``Needs repair``."""
    return value.replace("_", " ").capitalize()


def money(amount: dict[str, Any] | None) -> str:
    """``{"currency": "ZMW", "amount_minor": 5000050}`` -> ``ZMW 50,000.50``."""
    if not amount:
        return ""
    whole, cents = divmod(amount["amount_minor"], 100)
    return f"{amount['currency']} {whole:,}.{cents:02d}"


def totals(amounts: list[dict[str, Any]]) -> str:
    return "; ".join(money(amount) for amount in amounts) or "–"


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]


@dataclass(frozen=True)
class Part:
    """One part of the report: a table, or a list for each department."""

    title: str
    table: Table | None = None
    lists: list[tuple[str, list[str]]] = field(default_factory=list)
    note: str = ""


@dataclass(frozen=True)
class Report:
    school: str
    period: str  # for example "4th quarter 2026"
    scope: str
    prepared_on: date
    waiting: int
    parts: list[Part]
    board: list[Part]  # the shorter tables of the Research Board slides

    @property
    def caveat(self) -> str:
        text = "Compiled by iHub from approved records only."
        if self.waiting:
            text += f" {self.waiting} submitted record(s) still waiting for approval are left out."
        return text


def _of(entries: Sequence[Entry], unit: Unit, kind: EntryKind) -> list[dict[str, Any]]:
    found = [e.data for e in entries if e.department_id == unit.unit_id and e.kind is kind]
    return sorted(found, key=lambda d: str(d.get("title") or d.get("name") or d.get("partner")))


def citation(data: dict[str, Any]) -> str:
    """The citation as typed, else one made from the title, year and DOI."""
    if data.get("citation"):
        return clean(data["citation"])
    text = f"{data['title']} ({data['year']})."
    link = f"DOI: {data['doi']}" if data.get("doi") else data.get("url") or ""
    return clean(f"{text} {link}".strip())


def _dates(data: dict[str, Any]) -> str:
    start, end = data.get("start_date"), data.get("end_date")
    if start and end:
        return f"{start} to {end}"
    if end:
        return f"Ends {end}"
    return f"Starts {start}" if start else "Not given"


def _other_activity(entries: Sequence[Entry], unit: Unit) -> list[str]:
    lines = [
        f"Conference ({d['scope']}, {d['role']}): {d['title']}"
        + (f", {d['location']}" if d.get("location") else "")
        + (f". Paper: {d['paper_title']}" if d.get("paper_title") else "")
        for d in _of(entries, unit, EntryKind.CONFERENCE)
    ]
    lines += [
        f"Collaboration with {d['partner']}. {d.get('description', '')}".strip()
        for d in _of(entries, unit, EntryKind.COLLABORATION)
    ]
    lines += [
        f"Community outreach: {d['title']}. {d.get('description', '')}".strip()
        for d in _of(entries, unit, EntryKind.OUTREACH)
    ]
    return [clean(line) for line in lines]


def build_report(
    quarter: Quarter, school: str, prepared_on: date, school_departments: int
) -> Report:
    """``school_departments`` says how many the school has, so a part-report is labelled."""
    figures = summarise(quarter)
    units, entries = list(quarter.departments), quarter.current

    def per_department(title: str, lines, note: str = "") -> Part:
        return Part(title, lists=[(u.name, lines(u) or [NONE]) for u in units], note=note)

    def publications(title: str, *types: str) -> Part:
        return per_department(
            title,
            lambda u: [
                citation(d)
                for d in _of(entries, u, EntryKind.PUBLICATION)
                if d["publication_type"] in types
            ],
        )

    staff_rows, board_staff = [], []
    for unit in units:
        returns = _of(entries, unit, EntryKind.STAFFING)
        data = returns[0] if returns else None
        staff_rows.append(
            (unit.name, *(str(data[c]) if data else "–" for c in _STAFF_COLUMNS))
            if data
            else (unit.name, NOT_REPORTED, *["–"] * (len(_STAFF_COLUMNS) - 1))
        )
        board_staff.append(
            (
                unit.name,
                str(sum(data[f"{r}_female"] for r in ACADEMIC_RANKS)),
                str(sum(data[f"{r}_male"] for r in ACADEMIC_RANKS)),
                str(data["technical_support"]),
                str(data["postdocs"]),
                str(data["phd_students"]),
                str(data["masters_students"]),
            )
            if data
            else (unit.name, NOT_REPORTED, "–", "–", "–", "–", "–")
        )
    returned = [e.data for e in entries if e.kind is EntryKind.STAFFING]
    if returned:
        staff_rows.append(
            ("Total reported", *(str(sum(d[c] for d in returned)) for c in _STAFF_COLUMNS))
        )

    summary_rows, board_activity, condition_rows, funding_rows = [], [], [], []
    for unit, figure in zip(units, figures["departments"], strict=True):
        projects = _of(entries, unit, EntryKind.PROJECT)
        papers = [d["publication_type"] for d in _of(entries, unit, EntryKind.PUBLICATION)]
        proceedings = papers.count("conference_paper")
        books = papers.count("book") + papers.count("book_chapter")
        raised = funding([e for e in entries if e.department_id == unit.unit_id])
        outcomes = raised["grants"]
        innovations = len(_of(entries, unit, EntryKind.INNOVATION)) - raised["patents"]
        funding_rows.append(
            (
                unit.name,
                str(outcomes["submitted"]),
                str(outcomes["awarded"]),
                str(outcomes["not_awarded"]),
                totals(raised["awarded"]),
                totals(raised["project_value"]),
            )
        )
        summary_rows.append(
            (
                unit.name,
                *(str(sum(p["funding"] == funding for p in projects)) for funding in _FUNDING),
                str(papers.count("journal_article") + proceedings),
                str(papers.count("book")),
                str(papers.count("book_chapter")),
                str(innovations),
                str(raised["patents"]),
                str(sum(outcomes.values())),
                str(outcomes["awarded"]),
            )
        )
        board_activity.append(
            (
                unit.name,
                str(sum(p["status"] == "ongoing" for p in projects)),
                str(figure["counts"]["conference"]),
                str(papers.count("journal_article")),
                str(proceedings),
                str(books),
            )
        )
        if _of(entries, unit, EntryKind.EQUIPMENT):
            condition_rows.append((unit.name, *(str(n) for n in figure["equipment"].values())))
        else:  # nothing sent: not the same as no equipment
            condition_rows.append((unit.name, NOT_REPORTED, "–", "–", "–"))

    project_rows = [
        (
            unit.name,
            clean(d["title"]),
            clean(d["principal_investigator"]),
            clean(d.get("co_investigators", "")),
            _FUNDING[d["funding"]],
            words(d["status"]),
            _dates(d),
            clean(d.get("funder", "")),
            money(d.get("total_value")),
            money(d.get("school_allocation")),
        )
        for unit in units
        for d in _of(entries, unit, EntryKind.PROJECT)
    ]
    grant_rows = [
        (
            unit.name,
            clean(d["title"]),
            clean(d["funder"]),
            words(d["outcome"]),
            money(d.get("amount")),
            clean(d.get("notes", "")),
        )
        for unit in units
        for d in _of(entries, unit, EntryKind.GRANT)
    ]
    equipment_rows = [
        (
            unit.name,
            clean(d["name"]),
            words(d["category"]),
            str(d["quantity"]),
            words(d["status"]),
            clean(d.get("notes", "")),
        )
        for unit in units
        for d in _of(entries, unit, EntryKind.EQUIPMENT)
    ]
    plans = per_department(
        "Plans for next quarter",
        lambda u: [clean(d["description"]) for d in _of(entries, u, EntryKind.PLAN)],
    )
    parts = [
        Part(
            "Part A: Summary of current staffing levels",
            Table(("Department", *_STAFF_HEADINGS), staff_rows),
        ),
        Part(
            "Part B: Summary of research activities",
            Table(
                (
                    "Department",
                    "Internal collaborative projects",
                    "External collaborative projects",
                    "Self-generated projects",
                    "Publications (journal and conference)",
                    "Books",
                    "Book chapters",
                    "Innovations",
                    "Patents",
                    "Grant applications",
                    "Grants awarded",
                ),
                summary_rows,
            ),
            note="Designs and trade marks are not collected in iHub.",
        ),
        Part(
            "Part C: Details of the research activities",
            Table(
                (
                    "Department",
                    "Research project",
                    "Principal investigator",
                    "Co-investigators",
                    "Funding",
                    "Stage",
                    "Dates",
                    "Funder",
                    "Total value",
                    "School's share",
                ),
                project_rows,
            ),
            note="Amounts are in the currency entered; none are converted.",
        ),
        Part(
            "Part C (continued): Grant applications",
            Table(("Department", "Grant", "Funder", "Outcome", "Amount", "Note"), grant_rows),
        ),
        Part(
            "Part D: Research infrastructure status",
            Table(("Department", "Name", "Kind", "Number", "Condition", "Note"), equipment_rows),
        ),
        per_department(
            "Part E: Other research related activities",
            lambda u: _other_activity(entries, u),
        ),
        publications("Part F: Peer-reviewed publications", "journal_article"),
        publications("Part G: Publications in conference proceedings", "conference_paper"),
        publications("Part H: Published books", "book"),
        publications("Part I: Published book chapters", "book_chapter"),
        per_department(
            "Part J: Innovations, patents, products and services",
            lambda u: [
                clean(f"{words(d['innovation_type'])}: {d['title']}. {d.get('description', '')}")
                for d in _of(entries, u, EntryKind.INNOVATION)
            ],
        ),
        publications("Other publications", "other"),
        plans,
    ]
    attention = figures["attention"]
    follow_up = [
        clean(f"Past end date: {p['title']} ({p['department']}, {p['end_date']})")
        for p in attention["overdue_projects"]
    ] + [
        clean(f"{words(e['status'])}: {e['quantity']} x {e['name']} ({e['department']})")
        for e in attention["equipment_down"]
    ]
    board = [
        Part(
            "Staff and postgraduate students",
            Table(
                (
                    "Department",
                    "Academic (F)",
                    "Academic (M)",
                    "Technical",
                    "Post docs",
                    "PhD students",
                    "Master's students",
                ),
                board_staff,
            ),
        ),
        Part(
            "Research dissemination",
            Table(
                (
                    "Department",
                    "Ongoing projects",
                    "Conferences",
                    "Peer-reviewed publications",
                    "Conference proceedings",
                    "Books and chapters",
                ),
                board_activity,
            ),
        ),
        Part(
            "Research funding",
            Table(
                (
                    "Department",
                    "Grants waiting",
                    "Awarded",
                    "Not awarded",
                    "Amount awarded",
                    "Value of projects",
                ),
                funding_rows,
            ),
        ),
        Part(
            "Research infrastructure (number of items)",
            Table(
                ("Department", "Functional", "Needs repair", "Not functional", "Rehabilitation"),
                condition_rows,
            ),
        ),
        Part("Needs attention", lists=[("To follow up", follow_up or [NONE])]),
        plans,
    ]
    ordinal = ("1st", "2nd", "3rd", "4th")[quarter.period.quarter - 1]
    if len(units) == school_departments:
        scope = "All departments of the school"
    else:
        scope = f"{', '.join(unit.name for unit in units)} only"
    return Report(
        school=school,
        period=f"{ordinal} quarter {quarter.period.year}",
        scope=scope,
        prepared_on=prepared_on,
        waiting=quarter.waiting,
        parts=parts,
        board=board,
    )
