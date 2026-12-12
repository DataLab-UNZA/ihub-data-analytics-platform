"""The student dashboard's figures, built from the private mart with small counts hidden.

ADR-022: the records are personal data even though they are anonymised, so only totals leave
the API, and any count below :data:`MIN_COUNT` is hidden (``None``, marked as suppressed).
Groups smaller than that are merged into one "Other" group, and shares are given only when
both their parts are large enough. The insights are plain sentences worked out from the same
hidden-where-small figures, so they cannot reveal more than the charts.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from ihub.mart import students as queries
from ihub.mart.students import StudentFilter

MIN_COUNT = 5
OTHER = "Other (groups under 5)"
LEVELS = ("Undergraduate", "Postgraduate diploma", "Masters", "Doctorate", "Other")
AGE_ORDER = ("Under 25", "25 to 29", "30 to 39", "40 to 49", "50 and over", "Unknown")
TOP_PROGRAMMES = 10
TOP_SCHOOLS_FOR_INSIGHTS = 3
COVERAGE = (
    "Anonymised Student Information System extracts: the Computer Science undergraduates "
    "and the postgraduate students. Not the whole university."
)


def hidden(n: int | None) -> int | None:
    """``n``, or None when it is a small count that could single someone out."""
    if n is None:
        return None
    return n if n == 0 or n >= MIN_COUNT else None


def share(part: int | None, whole: int | None) -> float | None:
    """``part / whole`` rounded to 4 places, or None when either count is hidden."""
    if hidden(part) is None or hidden(whole) is None or not whole:
        return None
    return round(part / whole, 4)


def breakdown(
    pairs: list[tuple[str, int]], total: int, *, order: tuple[str, ...] = (), top: int = 0
) -> list[dict[str, Any]]:
    """``[{label, count, share, suppressed}]``: small groups merged into one "Other" group.

    ``order`` puts known labels in a fixed order (age bands); ``top`` keeps only the largest
    ``top`` groups and merges the rest.
    """
    if order:
        rank = {label: i for i, label in enumerate(order)}
        pairs = sorted(pairs, key=lambda p: (rank.get(p[0], len(order)), p[0]))
    kept, merged = [], 0
    for i, (label, n) in enumerate(pairs):
        if n < MIN_COUNT or (top and i >= top):
            merged += n
        else:
            kept.append((label, n))
    items = [{"label": label, "count": n, "share": share(n, total), "suppressed": False}
             for label, n in kept]  # fmt: skip
    if merged:
        items.append(
            {
                "label": OTHER if not top else "All others",
                "count": hidden(merged),
                "share": share(merged, total),
                "suppressed": hidden(merged) is None,
            }
        )
    return items


def school_table(db: Path, selected: StudentFilter) -> list[dict[str, Any]]:
    """One row per school: students and the shares that matter for planning."""
    totals = dict(queries.counts_by(db, "school", selected))
    by_status = queries.counts_by_two(db, "school", "status", selected)
    by_gender = queries.counts_by_two(db, "school", "gender", selected)
    by_level = queries.counts_by_two(db, "school", "level", selected)
    status: dict[str, dict[str, int]] = defaultdict(dict)
    for school, value, n in by_status:
        status[school][value] = n
    female = {school: n for school, value, n in by_gender if value == "F"}
    postgraduate: dict[str, int] = defaultdict(int)
    for school, level, n in by_level:
        if level not in ("Undergraduate", "Diploma or certificate", "Other"):
            postgraduate[school] += n
    rows = []
    for school, n in sorted(totals.items(), key=lambda kv: (-kv[1], kv[0])):
        rows.append(
            {
                "school": school,
                "students": hidden(n),
                "registered_share": share(status[school].get("Registered", 0), n),
                "awaiting_payment_share": share(status[school].get("Awaiting Payment", 0), n),
                "female_share": share(female.get(school, 0), n),
                "postgraduate_share": share(postgraduate.get(school, 0), n),
            }
        )
    return rows


def gender_by_level(db: Path, selected: StudentFilter) -> list[dict[str, Any]]:
    """Female and male shares within each level of study (for the gender-parity chart)."""
    cells: dict[str, dict[str, int]] = defaultdict(dict)
    for level, gender, n in queries.counts_by_two(db, "level", "gender", selected):
        cells[level][gender] = n
    rows = []
    for level in [lv for lv in LEVELS if lv in cells] + sorted(set(cells) - set(LEVELS)):
        total = sum(cells[level].values())
        rows.append(
            {
                "level": level,
                "students": hidden(total),
                "female_share": share(cells[level].get("F", 0), total),
                "male_share": share(cells[level].get("M", 0), total),
            }
        )
    return rows


def _pct(value: float | None) -> str:
    return f"{value * 100:.0f}%" if value is not None else "a hidden share"


def insights(head: dict[str, Any], status: list[dict], sponsor: list[dict],
             schools: list[dict], gender: list[dict]) -> list[str]:  # fmt: skip
    """Short, plain findings for the people who plan registration, funding and support."""
    found: list[str] = []
    students = head["students"]
    if not students:
        return found
    not_registered = 1 - head["registered_share"] if head["registered_share"] is not None else None
    waiting = [s for s in status if s["label"].startswith("Awaiting") and s["count"]]
    unknown = next((s for s in status if s["label"] == "Not recorded" and s["count"]), None)
    if not_registered is not None and waiting:
        biggest = max(waiting, key=lambda s: s["count"])
        line = (
            f"{_pct(not_registered)} of students are not yet fully registered; the largest "
            f"stage is “{biggest['label'].lower()}” ({biggest['count']:,} students)"
        )
        if unknown:
            line += f", and {unknown['count']:,} have no status recorded in the SIS"
        found.append(line + ".")
    payment = [s for s in schools if s["awaiting_payment_share"] is not None]
    if payment:
        top = sorted(payment, key=lambda s: -s["awaiting_payment_share"])[:TOP_SCHOOLS_FOR_INSIGHTS]
        found.append(
            "Highest shares awaiting payment: "
            + "; ".join(f"{s['school']} ({_pct(s['awaiting_payment_share'])})" for s in top)
            + "."
        )
    self_funded = next((s for s in sponsor if s["label"] == "Self-sponsored"), None)
    grz = next((s for s in sponsor if s["label"] == "Government of Zambia"), None)
    if self_funded and self_funded["share"] is not None:
        line = f"{_pct(self_funded['share'])} of students pay their own fees"
        if grz and grz["share"] is not None:
            line += f"; the Government of Zambia sponsors {_pct(grz['share'])}"
        found.append(line + ".")
    doctorate = next((g for g in gender if g["level"] == "Doctorate"), None)
    if head["female_share"] is not None:
        line = f"Women are {_pct(head['female_share'])} of students"
        if doctorate and doctorate["female_share"] is not None:
            line += f" and {_pct(doctorate['female_share'])} of doctoral students"
        found.append(line + ".")
    if head["international_share"] is not None:
        found.append(f"{_pct(head['international_share'])} of students come from outside Zambia.")
    if head["median_age"] is not None and head["postgraduate_share"]:
        found.append(
            f"The median age is {head['median_age']:.0f}: "
            f"{_pct(head['postgraduate_share'])} of these students are postgraduates, many "
            "studying alongside work."
        )
    return found


def summary(db: Path, selected: StudentFilter) -> dict[str, Any]:
    """Everything the student dashboard shows for one school and level (or all)."""
    raw = queries.headline(db, selected)
    total = raw["students"]
    head = {
        "students": hidden(total),
        "registered": hidden(raw["registered"]),
        "registered_share": share(raw["registered"], total),
        "postgraduate_share": share(raw["postgraduate"], total),
        "female_share": share(raw["female"], total),
        "international_share": share(raw["international"], total),
        "self_sponsored_share": share(raw["self_sponsored"], total),
        "repeat_year": hidden(raw["repeat_year"]),
        "median_age": raw["median_age"] if total and total >= MIN_COUNT else None,
    }

    def counts(group: str, **kwargs: Any) -> list[dict[str, Any]]:
        return breakdown(queries.counts_by(db, group, selected), total, **kwargs)

    status = counts("status")
    sponsor = counts("sponsor")
    schools = school_table(db, selected)
    gender = gender_by_level(db, selected)
    nationality = [item for item in counts("nationality") if item["label"] != "ZAMBIAN"]
    return {
        "available": True,
        "period": raw["period"],
        "coverage": COVERAGE,
        "min_count": MIN_COUNT,
        "filters": {"school": selected.school, "level": selected.level},
        "schools": [{"id": i, "name": n} for i, n in queries.schools(db)],
        "levels": [lv for lv in LEVELS if lv != "Other"],
        "headline": head,
        "level": counts("level", order=LEVELS),
        "status": status,
        "sponsor": sponsor,
        "age_band": counts("age_band", order=AGE_ORDER),
        "year_of_study": counts("year_of_study", order=tuple(str(i) for i in range(1, 10))),
        "programmes": counts("programme", top=TOP_PROGRAMMES),
        "nationalities": nationality,
        "gender_by_level": gender,
        "school_table": schools,
        "insights": insights(head, status, sponsor, schools, gender),
        "quality": queries.data_quality(db),
    }
