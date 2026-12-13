"""Student dashboard aggregates (ADR-022): the mart step.

Only aggregates leave this module. A count of 1 to 4 in a breakdown is suppressed (None, shown
as "fewer than 5") and a share needs at least 10 students behind it (ADR-022, decision 5).
Charts are returned in the shape of an explore query result (``columns`` and ``rows``), so
the web app draws them with the same chart component as Explore and dashboards.
"""

from __future__ import annotations

import statistics
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from typing import Any

from ihub.students.records import (
    DOCTORATE,
    GOVERNMENT,
    LEVELS,
    MASTERS,
    NOT_RECORDED,
    POSTGRADUATE_LEVELS,
    SELF,
    SPONSOR_GROUPS,
    STATUS_ORDER,
    UNDERGRADUATE,
    Enrolment,
)
from ihub.students.source import StudentRecords

MIN_COUNT = 5
"""Counts below this (and above zero) are suppressed."""
MIN_BASE = 10
"""A share is only given when it rests on at least this many students."""

AGE_BANDS: tuple[tuple[str, int, int], ...] = (
    ("Under 20", 0, 19),
    ("20–24", 20, 24),
    ("25–29", 25, 29),
    ("30–34", 30, 34),
    ("35–39", 35, 39),
    ("40–49", 40, 49),
    ("50 and over", 50, 200),
)
TOP_COUNTRIES = 10
TOP_PROGRAMMES = 12
REGISTERED = "Registered"
AWAITING_PAYMENT = "Awaiting payment"


@dataclass(frozen=True)
class Selection:
    """The dashboard's filters: one school and one study level, or all."""

    school: str | None = None
    level: str | None = None

    def matches(self, item: Enrolment) -> bool:
        return (not self.school or item.school == self.school) and (
            not self.level or item.level == self.level
        )


def shown(count: int) -> int | None:
    """A count as it may be shown: None when it is small enough to point at someone."""
    return None if 0 < count < MIN_COUNT else count


def share(part: int, whole: int) -> float | None:
    """``part / whole``, or None when it is not meaningful or not safe.

    It is withheld when ``whole`` is under 10, and when ``part`` is a suppressed count (1 to
    4), since a share and a total together give the count back.
    """
    if whole < MIN_BASE or shown(part) is None:
        return None
    return round(part / whole, 4)


def _result(
    dims: Sequence[tuple[str, str]],
    metrics: Sequence[tuple[str, str]],
    rows: list[list[Any]],
) -> dict[str, Any]:
    """An explore-shaped result. ``dims`` and ``metrics`` are (label, format) pairs."""
    columns = [
        {"key": f"c{i}", "label": label, "type": "string", "is_metric": False, "format": fmt}
        for i, (label, fmt) in enumerate(dims)
    ] + [
        {"key": f"m{i}", "label": label, "type": "number", "is_metric": True, "format": fmt}
        for i, (label, fmt) in enumerate(metrics)
    ]
    suppressed = sum(1 for row in rows for value in row[len(dims) :] if value is None)
    return {"columns": columns, "rows": rows, "row_count": len(rows), "suppressed": suppressed}


def _order(values: Iterable[str], preferred: Sequence[str]) -> list[str]:
    """Distinct values, in ``preferred`` order first, then by name."""
    present = set(values)
    return [v for v in preferred if v in present] + sorted(present - set(preferred))


def _cross(
    items: Sequence[Enrolment],
    first: Callable[[Enrolment], str | None],
    second: Callable[[Enrolment], str | None],
    first_order: Sequence[str],
    second_order: Sequence[str],
    labels: tuple[str, str],
) -> dict[str, Any]:
    """Counts of ``items`` by two groupings, as rows in chart order (suppressed below 5)."""
    counts = Counter((first(i), second(i)) for i in items)
    counts = Counter({key: n for key, n in counts.items() if key[0] and key[1]})
    rows = [
        [a, b, shown(counts[(a, b)])]
        for a in _order((k[0] for k in counts), first_order)
        for b in _order((k[1] for k in counts), second_order)
        if counts[(a, b)]
    ]
    return _result([(labels[0], "number"), (labels[1], "number")], [("Students", "number")], rows)


def _shares(
    items: Sequence[Enrolment],
    group: Callable[[Enrolment], str],
    test: Callable[[Enrolment], bool],
    label: str,
    metric: str,
    order: Sequence[str] = (),
    descending: bool = True,
) -> dict[str, Any]:
    """The share of each group passing ``test``; groups under 10 students are left out."""
    totals: Counter[str] = Counter(group(i) for i in items)
    hits: Counter[str] = Counter(group(i) for i in items if test(i))
    rows = [[g, share(hits[g], n)] for g, n in totals.items() if n >= MIN_BASE]
    if order:
        rows.sort(key=lambda r: order.index(r[0]) if r[0] in order else len(order))
    else:
        rows.sort(key=lambda r: r[1] or 0, reverse=descending)
    return _result([(label, "number")], [(metric, "percent")], rows)


def _top(
    counts: Counter[str], label: str, limit: int, other_label: str | None = "Other"
) -> dict[str, Any]:
    """The largest groups (5 students or more), with the rest folded into one row.

    ``other_label=None`` leaves the rest out (when it would dwarf the groups shown).
    """
    big = [(name, n) for name, n in counts.most_common() if n >= MIN_COUNT][:limit]
    rest = sum(counts.values()) - sum(n for _, n in big)
    rows = [[name, n] for name, n in big]
    if rest and other_label:
        rows.append([other_label, shown(rest)])
    return _result([(label, "number")], [("Students", "number")], rows)


def _levels(items: Sequence[Enrolment]) -> dict[str, Any]:
    """Students per level, in level order, so each level keeps its colour across charts."""
    counts = Counter(i.level for i in items)
    rows = [[level, shown(counts[level])] for level in LEVELS if counts[level]]
    return _result([("Level", "number")], [("Students", "number")], rows)


def age_band(age: int | None) -> str | None:
    if age is None:
        return None
    return next((name for name, low, high in AGE_BANDS if low <= age <= high), None)


def _year_label(item: Enrolment) -> str | None:
    return f"Year {item.year_of_study}" if item.year_of_study else None


def _charts(items: Sequence[Enrolment]) -> list[dict[str, Any]]:
    school_totals = Counter(i.school for i in items)
    schools_by_size = [s for s, _ in school_totals.most_common()]
    international = [i for i in items if i.international]
    countries = Counter(i.nationality for i in international)
    programmes = Counter(i.programme for i in items)
    year_order = [f"Year {n}" for n in range(1, 10)]
    age_order = [name for name, _, _ in AGE_BANDS]
    status_order = list(STATUS_ORDER)

    def chart(
        id_: str, title: str, question: str, viz: str, result: dict[str, Any], **options: Any
    ) -> dict[str, Any]:
        return {
            "id": id_,
            "title": title,
            "question": question,
            "viz": viz,
            "options": options,
            "result": result,
        }

    return [
        chart(
            "school-level",
            "Students by school and level",
            "Where are students enrolled, and at what level?",
            "bar",
            _cross(
                items,
                lambda i: i.school,
                lambda i: i.level,
                schools_by_size,
                LEVELS,
                ("School", "Level"),
            ),
            horizontal=True,
            stacked=True,
            y_label="",
        ),
        chart(
            "level-mix",
            "Level of study",
            "How are students split across undergraduate and postgraduate levels?",
            "pie",
            _levels(items),
            donut=True,
            show_values=True,
        ),
        chart(
            "female-share-by-school",
            "Women's share by school",
            "Where is enrolment closest to, and furthest from, gender parity?",
            "bar",
            _shares(
                [i for i in items if i.gender != NOT_RECORDED],
                lambda i: i.school,
                lambda i: i.gender == "Female",
                "School",
                "Female share",
            ),
            horizontal=True,
            show_legend=False,
        ),
        chart(
            "age-by-level",
            "Age profile by level",
            "How old are students at each level of study?",
            "bar",
            _cross(
                [i for i in items if i.age is not None],
                lambda i: age_band(i.age),
                lambda i: i.level,
                age_order,
                LEVELS,
                ("Age", "Level"),
            ),
            stacked=True,
        ),
        chart(
            "status-by-level",
            "Registration status by level",
            "How far has each level got with registration this semester?",
            "bar",
            _cross(
                items,
                lambda i: i.level,
                lambda i: i.status,
                LEVELS,
                status_order,
                ("Level", "Status"),
            ),
            stacked=True,
        ),
        chart(
            "registered-share-by-school",
            "Fully registered, by school",
            "Which schools have the most students still to complete registration?",
            "bar",
            _shares(
                _with_status(items),
                lambda i: i.school,
                lambda i: i.status == REGISTERED,
                "School",
                "Registered",
                descending=False,
            ),
            horizontal=True,
            show_legend=False,
        ),
        chart(
            "sponsor-by-level",
            "Sponsorship by level",
            "Who pays for students' studies at each level?",
            "bar",
            _cross(
                items,
                lambda i: i.level,
                lambda i: i.sponsor_group,
                LEVELS,
                SPONSOR_GROUPS,
                ("Level", "Sponsor"),
            ),
            stacked=True,
        ),
        chart(
            "awaiting-payment-by-sponsor",
            "Awaiting payment, by sponsor",
            "Does waiting on payment depend on who sponsors the student?",
            "bar",
            _shares(
                _with_status(items),
                lambda i: i.sponsor_group,
                lambda i: i.status == AWAITING_PAYMENT,
                "Sponsor",
                "Awaiting payment",
                order=SPONSOR_GROUPS,
            ),
            show_legend=False,
            show_values=True,
        ),
        chart(
            "international-by-country",
            "International students by nationality",
            "Which countries do international students come from?",
            "bar",
            _top(countries, "Country", TOP_COUNTRIES, "Other countries"),
            horizontal=True,
            show_legend=False,
        ),
        chart(
            "year-by-level",
            "Year of study by level",
            "How are students spread across the years of their programme?",
            "bar",
            _cross(items, _year_label, lambda i: i.level, year_order, LEVELS, ("Year", "Level")),
            stacked=True,
        ),
        chart(
            "top-programmes",
            "Largest programmes",
            f"Which {TOP_PROGRAMMES} programmes enrol the most students?",
            "bar",
            _top(programmes, "Programme", TOP_PROGRAMMES, None),
            horizontal=True,
            show_legend=False,
        ),
    ]


def _pct(value: float | None) -> str:
    if value is None:
        return "–"
    if 0 < value < 0.01:
        return "under 1%"
    return f"{value * 100:.0f}%"


def _with_status(items: Iterable[Enrolment]) -> list[Enrolment]:
    """Enrolments whose registration status is recorded: the base of every status share."""
    return [i for i in items if i.status != NOT_RECORDED]


def _count(n: int) -> str:
    value = shown(n)
    return "fewer than 5" if value is None else f"{value:,}"


def _kpis(items: Sequence[Enrolment]) -> list[dict[str, Any]]:
    students = {i.anon_id for i in items}
    postgraduates = {i.anon_id for i in items if i.level in POSTGRADUATE_LEVELS}
    known_gender = [i for i in items if i.gender != NOT_RECORDED]
    known_nation = [i for i in items if i.international is not None]
    ages = [i.age for i in items if i.age is not None]
    n = len(items)
    with_status = _with_status(items)
    awaiting = sum(i.status == AWAITING_PAYMENT for i in items)
    return [
        {
            "key": "students",
            "label": "Students",
            "value": shown(len(students)),
            "format": "number",
            "note": f"{_count(n)} enrolments",
        },
        {
            "key": "postgraduates",
            "label": "Postgraduate students",
            "value": shown(len(postgraduates)),
            "format": "number",
            "note": "Diploma, master's and doctorate",
        },
        {
            "key": "female",
            "label": "Women",
            "value": share(sum(i.gender == "Female" for i in known_gender), len(known_gender)),
            "format": "percent",
            "note": "Share of students with a recorded gender",
        },
        {
            "key": "international",
            "label": "International",
            "value": share(sum(bool(i.international) for i in known_nation), len(known_nation)),
            "format": "percent",
            "note": "Not Zambian nationals",
        },
        {
            "key": "registered",
            "label": "Fully registered",
            "value": share(sum(i.status == REGISTERED for i in with_status), len(with_status)),
            "format": "percent",
            "note": f"Of records with a status; {_count(awaiting)} awaiting payment",
        },
        {
            "key": "government",
            "label": "Government sponsored",
            "value": share(sum(i.sponsor_group == GOVERNMENT for i in items), n),
            "format": "percent",
            "note": "Fully or partly funded by GRZ",
        },
        {
            "key": "age",
            "label": "Median age",
            "value": int(statistics.median(ages)) if len(ages) >= MIN_BASE else None,
            "format": "number",
            "note": "Years, at the start of the academic year",
        },
        {
            "key": "repeat",
            "label": "Repeating a year",
            "value": shown(sum("repeat" in i.mode.lower() for i in items)),
            "format": "number",
            "note": "Registered in repeat-year mode",
        },
    ]


def _median_age(items: Iterable[Enrolment], level: str) -> int | None:
    ages = [i.age for i in items if i.level == level and i.age is not None]
    return int(statistics.median(ages)) if len(ages) >= MIN_BASE else None


def _insights(items: Sequence[Enrolment]) -> list[dict[str, str]]:
    """Plain-language findings worked out from the data; each is skipped when it cannot hold."""
    out: list[dict[str, str]] = []
    n = len(items)

    # Registration and money.
    with_status = _with_status(items)
    registered = share(sum(i.status == REGISTERED for i in with_status), len(with_status))
    by_sponsor: dict[str, float | None] = {}
    for group in (SELF, GOVERNMENT):
        members = [i for i in with_status if i.sponsor_group == group]
        by_sponsor[group] = share(sum(i.status == AWAITING_PAYMENT for i in members), len(members))
    if registered is not None:
        text = (
            f"{_pct(registered)} of enrolments with a recorded status have completed"
            " registration this semester."
        )
        own, grz = by_sponsor[SELF], by_sponsor[GOVERNMENT]
        if own is not None and grz is not None:
            text += (
                f" {_pct(own)} of self-sponsored students are awaiting payment, against"
                f" {_pct(grz)} of government-sponsored students."
            )
        out.append({"topic": "Registration", "title": "Registration progress", "text": text})

    # Gender parity across schools.
    schools: dict[str, list[Enrolment]] = {}
    for i in items:
        if i.gender != NOT_RECORDED:
            schools.setdefault(i.school, []).append(i)
    female = {
        s: share(sum(i.gender == "Female" for i in group), len(group))
        for s, group in schools.items()
    }
    female = {s: v for s, v in female.items() if v is not None}
    overall = share(
        sum(i.gender == "Female" for g in schools.values() for i in g),
        sum(len(g) for g in schools.values()),
    )
    if overall is not None:
        text = f"Women are {_pct(overall)} of students."
        if len(female) >= 2:
            low = min(female, key=female.__getitem__)
            high = max(female, key=female.__getitem__)
            text += (
                f" The share is lowest in the {low} ({_pct(female[low])})"
                f" and highest in the {high} ({_pct(female[high])})."
            )
        out.append({"topic": "Equity", "title": "Gender balance", "text": text})

    # International reach.
    known = [i for i in items if i.international is not None]
    intl = [i for i in known if i.international]
    intl_share = share(len(intl), len(known))
    if intl_share is not None and intl:
        top = [c for c, k in Counter(i.nationality for i in intl).most_common(3) if k >= MIN_COUNT]
        text = f"{_pct(intl_share)} of students are international."
        if top:
            names = top[0] if len(top) == 1 else ", ".join(top[:-1]) + f" and {top[-1]}"
            text += f" The largest groups come from {names}."
        out.append({"topic": "Reach", "title": "International students", "text": text})

    # Age at each level.
    ages = {level: _median_age(items, level) for level in (UNDERGRADUATE, MASTERS, DOCTORATE)}
    parts = [f"{level.lower()} {age}" for level, age in ages.items() if age is not None]
    if parts:
        out.append(
            {
                "topic": "Profile",
                "title": "Age at each level",
                "text": "Median age by level: " + ", ".join(parts) + ".",
            }
        )

    # Postgraduates past the usual length of their programme.
    masters = [
        i
        for i in items
        if i.level == MASTERS
        and i.year_of_study
        and not i.programme.lower().startswith("master of medicine")
    ]
    late = sum(i.year_of_study >= 3 for i in masters if i.year_of_study)
    late_share = share(late, len(masters))
    if late_share is not None and shown(late):
        out.append(
            {
                "topic": "Progression",
                "title": "Master's students beyond year two",
                "text": f"{shown(late)} master's students ({_pct(late_share)}) are in year three or"
                " later of a programme that usually takes two years (Master of Medicine, a"
                " four-year programme, is left out).",
            }
        )

    # Concentration.
    school_counts = Counter(i.school for i in items)
    if len(school_counts) >= 2 and n >= MIN_BASE:
        school, count = school_counts.most_common(1)[0]
        out.append(
            {
                "topic": "Concentration",
                "title": "Largest school",
                "text": f"The {school} has {_pct(count / n)} of enrolments in this view.",
            }
        )
    return out


def _coverage(items: Sequence[Enrolment]) -> list[str]:
    """Warnings about what the extract does and does not cover (ADR-022, decision 7)."""
    notes = []
    undergraduate = {i.programme for i in items if i.level == UNDERGRADUATE}
    if 0 < len(undergraduate) <= 3:
        notes.append(
            "Undergraduate figures cover only "
            + ", ".join(sorted(undergraduate))
            + ", so undergraduate and postgraduate numbers cannot be compared university-wide."
        )
    years = sorted({i.academic_year for i in items})
    if len(years) == 1:
        notes.append(f"All figures are for {years[0]}: there are no trends until more extracts.")
    return notes


def _quality(records: StudentRecords, items: Sequence[Enrolment]) -> list[dict[str, Any]]:
    return [
        {"label": "Extract files read", "value": len(records.files)},
        {"label": "Rows read", "value": records.rows_read},
        {"label": "Repeated records merged", "value": records.duplicates_merged},
        {"label": "Rows without a student or programme", "value": records.rows_unusable},
        {
            "label": "Registration status not recorded",
            "value": sum(i.status == NOT_RECORDED for i in items),
        },
        {
            "label": "Sponsor not recorded",
            "value": sum(i.sponsor_group == NOT_RECORDED for i in items),
        },
        {"label": "Birth year missing or implausible", "value": sum(i.age is None for i in items)},
    ]


def dashboard(records: StudentRecords, selection: Selection | None = None) -> dict[str, Any]:
    """Everything the student dashboard shows for one selection (all students by default)."""
    selection = selection or Selection()
    every = records.enrolments
    items = [i for i in every if selection.matches(i)]
    years = sorted({i.academic_year for i in every})
    return {
        "available": True,
        "academic_year": years[-1] if years else None,
        "selection": {"school": selection.school, "level": selection.level},
        "options": {
            "schools": sorted({i.school for i in every}),
            "levels": _order((i.level for i in every), LEVELS),
        },
        "kpis": _kpis(items),
        "insights": _insights(items),
        "charts": _charts(items),
        "coverage": _coverage(items),
        "quality": _quality(records, items),
        "skipped_files": list(records.skipped),
        "min_count": MIN_COUNT,
    }


def headline(records: StudentRecords) -> dict[str, Any]:
    """The few figures the institutional dashboard shows (true for any extract)."""
    kpis = {k["key"]: k["value"] for k in _kpis(records.enrolments)}
    years = sorted({i.academic_year for i in records.enrolments})
    return {
        "available": True,
        "academic_year": years[-1] if years else None,
        "students": kpis["students"],
        "postgraduates": kpis["postgraduates"],
        "female_share": kpis["female"],
        "international_share": kpis["international"],
        "registered_share": kpis["registered"],
    }
