"""The content of a quarterly report, independent of the file it is written to (ADR-020, ADR-021).

:func:`build_report` is the one function that gathers what a report says. The Word, PDF, Excel
and PowerPoint writers each take its :class:`Report` and only lay it out, so the four files
cannot drift apart. A report holds:

* ``summary``: the dashboard, section by section, from the same figures the dashboard draws;
* ``parts``: the parts of the university's quarterly research form (A to J; Part D, research
  infrastructure, is not collected in iHub), listing the approved records behind the figures;
* ``board``: the sections of the school's presentation to the Research Board.

Amounts stay in the currency entered; none are converted.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import date
from typing import Any, Literal

from ihub.reporting.models import Entry, EntryKind, Unit
from ihub.reporting.payloads import ACADEMIC_RANKS
from ihub.reporting.summary import (
    FUNDING_LABELS,
    NOT_REPORTED,
    Quarter,
    funding,
    money,
    quarter_name,
    summarise,
    totals,
)

__all__ = ["NONE", "NOT_REPORTED", "Chart", "Part", "Report", "Series", "Table", "build_report"]

NONE = "NONE"  # as the form writes an empty part
NOTHING_TO_FOLLOW_UP = "Nothing to follow up."
FORM_NOTE = "Part D of the university's form (research infrastructure) is not collected in iHub."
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


@dataclass(frozen=True)
class Table:
    header: tuple[str, ...]
    rows: list[tuple[str, ...]]


@dataclass(frozen=True)
class Series:
    name: str
    values: tuple[int, ...]


@dataclass(frozen=True)
class Chart:
    """The data of one chart; :mod:`ihub.reporting.charts` draws it."""

    key: str
    kind: Literal["radar", "diverging", "donut", "stacked_columns"]
    title: str
    categories: tuple[str, ...]
    series: tuple[Series, ...]


@dataclass(frozen=True)
class Part:
    """One part of the report: a table, or a list for each department, perhaps with a chart."""

    title: str
    table: Table | None = None
    lists: list[tuple[str, list[str]]] = field(default_factory=list)
    note: str = ""
    chart: Chart | None = None
    sheet: str = ""  # its sheet's name in Excel (at most 31 characters)


@dataclass(frozen=True)
class Report:
    school: str
    period: str  # for example "4th quarter 2026"
    scope: str
    prepared_on: date
    waiting: int
    headline: list[dict[str, str]]  # the dashboard's four headline figures
    summary: list[Part]
    parts: list[Part]
    board: list[Part]

    @property
    def caveat(self) -> str:
        text = "Compiled by iHub from approved records only."
        if self.waiting:
            text += f" {self.waiting} submitted record(s) still waiting for approval are left out."
        return text

    @property
    def form_note(self) -> str:
        return FORM_NOTE

    @property
    def charts(self) -> list[Chart]:
        """Every chart once, in the order it first appears."""
        found: dict[str, Chart] = {}
        for part in [*self.summary, *self.board]:
            if part.chart:
                found.setdefault(part.chart.key, part.chart)
        return list(found.values())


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


# --- the dashboard, section by section ------------------------------------------------------


def _summary(figures: dict[str, Any]) -> tuple[list[Part], dict[str, Chart]]:
    """The dashboard's cards as parts, and its charts by key."""
    now = quarter_name(figures["period"])
    before = quarter_name(figures["previous"]) if figures["previous"] else None
    activity = figures["activity"]
    charts: dict[str, Chart] = {}

    series = [Series(now, tuple(row["current"] for row in activity))]
    header: tuple[str, ...] = ("Kind", now)
    rows = [(row["label"], str(row["current"])) for row in activity]
    if before:
        series.insert(0, Series(before, tuple(row["previous"] for row in activity)))
        header = ("Kind", before, now)
        rows = [(row["label"], str(row["previous"]), str(row["current"])) for row in activity]
    charts["activity"] = Chart(
        "activity",
        "radar",
        "Research activity",
        tuple(row["label"] for row in activity),
        tuple(series),
    )
    activity_part = Part(
        "Research activity",
        Table(header, rows),
        note="Approved records, compared with the quarter before.",
        chart=charts["activity"],
    )

    staffing = figures["staffing"]
    if staffing:
        ranks = staffing["ranks"]
        charts["staffing"] = Chart(
            "staffing",
            "diverging",
            "Academic staff by rank",
            tuple(row["label"] for row in ranks),
            (
                Series("Female", tuple(row["female"] for row in ranks)),
                Series("Male", tuple(row["male"] for row in ranks)),
            ),
        )
        staff_rows = [(row["label"], str(row["female"]), str(row["male"])) for row in ranks]
        staff_rows.append(("All ranks", str(staffing["female"]), str(staffing["male"])))
    else:
        staff_rows = []
    staff_part = Part(
        "Academic staff by rank",
        Table(("Rank", "Female", "Male"), staff_rows),
        note="" if staffing else "No approved staffing return for this choice.",
        chart=charts.get("staffing"),
    )

    types = figures["publications_by_type"]
    if any(row["count"] for row in types):
        charts["publications"] = Chart(
            "publications",
            "donut",
            "Publications by type",
            tuple(row["label"] for row in types),
            (Series("Publications", tuple(row["count"] for row in types)),),
        )
    publication_part = Part(
        "Publications by type",
        Table(("Type", "Publications"), [(row["label"], str(row["count"])) for row in types]),
        chart=charts.get("publications"),
    )

    stages = figures["projects_by_stage"]
    if any(any(row["counts"]) for row in stages["funding"]):
        charts["projects"] = Chart(
            "projects",
            "stacked_columns",
            "Research projects by stage",
            tuple(stage["label"] for stage in stages["stages"]),
            tuple(Series(row["label"], tuple(row["counts"])) for row in stages["funding"]),
        )
    project_part = Part(
        "Research projects by stage",
        Table(
            ("Stage", *(row["label"] for row in stages["funding"])),
            [
                (stage["label"], *(str(row["counts"][i]) for row in stages["funding"]))
                for i, stage in enumerate(stages["stages"])
            ],
        ),
        note="Each stage split by how the project is funded.",
        chart=charts.get("projects"),
    )

    departments = figures["departments"]
    summary = [
        Part(
            "Key figures",
            Table(
                ("Figure", "Value", "Note"),
                [(h["label"], h["value"], h["note"]) for h in figures["headline"]],
            ),
        ),
        activity_part,
        staff_part,
        publication_part,
        project_part,
        Part(
            "Grants, patents and funding",
            Table(("Item", "Value"), [(f["label"], f["value"]) for f in figures["funding_facts"]]),
            note="Approved records; amounts in the currency entered, not converted.",
        ),
        Part(
            "Needs attention",
            lists=[("To follow up", figures["follow_up"] or [NOTHING_TO_FOLLOW_UP])],
        ),
        Part(
            "Departments",
            Table(
                (
                    "Department",
                    *(row["label"] for row in activity),
                    "Academic staff",
                    "Students per academic",
                ),
                [
                    (
                        clean(d["name"]),
                        *(str(d["counts"][row["kind"]]) for row in activity),
                        str(d["staffing"]["academic"]) if d["staffing"] else NOT_REPORTED,
                        str(d["staffing"]["students_per_academic"] or "–")
                        if d["staffing"]
                        else "–",
                    )
                    for d in departments
                ],
            ),
            note="Approved records, listed by name (not ranked).",
        ),
    ]
    return summary, charts


# --- the whole report -----------------------------------------------------------------------


def build_report(
    quarter: Quarter, school: str, prepared_on: date, school_departments: int
) -> Report:
    """``school_departments`` says how many the school has, so a part-report is labelled."""
    figures = summarise(quarter)
    units, entries = list(quarter.departments), quarter.current
    summary, charts = _summary(figures)

    def per_department(title: str, sheet: str, lines, note: str = "") -> Part:
        return Part(
            title,
            lists=[(u.name, lines(u) or [NONE]) for u in units],
            note=note,
            sheet=sheet,
        )

    def publications(title: str, sheet: str, *types: str) -> Part:
        return per_department(
            title,
            sheet,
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
            (unit.name, *(str(data[c]) for c in _STAFF_COLUMNS))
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

    summary_rows, board_activity, funding_rows = [], [], []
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
                *(str(sum(p["funding"] == kind for p in projects)) for kind in FUNDING_LABELS),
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

    project_rows = [
        (
            unit.name,
            clean(d["title"]),
            clean(d["principal_investigator"]),
            clean(d.get("co_investigators", "")),
            FUNDING_LABELS[d["funding"]],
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
    plans = per_department(
        "Plans for next quarter",
        "Plans",
        lambda u: [clean(d["description"]) for d in _of(entries, u, EntryKind.PLAN)],
    )
    parts = [
        Part(
            "Part A: Summary of current staffing levels",
            Table(("Department", *_STAFF_HEADINGS), staff_rows),
            sheet="Part A",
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
            sheet="Part B",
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
            sheet="Part C",
        ),
        Part(
            "Part C (continued): Grant applications",
            Table(("Department", "Grant", "Funder", "Outcome", "Amount", "Note"), grant_rows),
            sheet="Part C grants",
        ),
        per_department(
            "Part E: Other research related activities",
            "Part E",
            lambda u: _other_activity(entries, u),
        ),
        publications("Part F: Peer-reviewed publications", "Part F", "journal_article"),
        publications(
            "Part G: Publications in conference proceedings", "Part G", "conference_paper"
        ),
        publications("Part H: Published books", "Part H", "book"),
        publications("Part I: Published book chapters", "Part I", "book_chapter"),
        per_department(
            "Part J: Innovations, patents, products and services",
            "Part J",
            lambda u: [
                clean(f"{words(d['innovation_type'])}: {d['title']}. {d.get('description', '')}")
                for d in _of(entries, u, EntryKind.INNOVATION)
            ],
        ),
        # The university's form has no part for theses, so, like other publications, they
        # follow its lettered parts unlettered.
        publications("Theses", "Theses", "thesis"),
        publications("Other publications", "Other publications", "other"),
        plans,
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
            chart=charts.get("staffing"),
        ),
        # Its numbers stand beside the radar, so it has no table of its own.
        Part("Research activity", note=summary[1].note, chart=charts["activity"]),
        Part(
            "Publications and dissemination",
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
            chart=charts.get("publications"),
        ),
        Part(
            "Research projects and funding",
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
            note="Amounts are in the currency entered; none are converted.",
            chart=charts.get("projects"),
        ),
        summary[5],  # grants, patents and funding, as the dashboard lists them
        summary[7],  # departments
        Part("Challenges", lists=summary[6].lists),
        Part("Way forward", lists=plans.lists),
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
        headline=figures["headline"],
        summary=[replace(part, sheet="Summary") for part in summary],
        parts=parts,
        board=board,
    )
