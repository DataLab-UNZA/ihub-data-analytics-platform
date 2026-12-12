"""Read-only queries on the private student mart (ADR-022).

Every function returns counts grouped by one attribute; nothing returns a row about a student
or an ``AnonId``. Hiding small counts is the job of :mod:`ihub.students.summary`. Same rules as
:mod:`ihub.mart.research`: only SQL here, every value a query parameter, and a missing
database becomes ``MartUnavailableError``.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ihub.mart._duckdb import fetch

FACT = "marts.fact_student_enrolment"
STAGING = "staging.stg_unza_sis__enrolments"

#: The attributes the dashboard groups by, mapped to their column. Only these can be grouped,
#: so no request can choose a column.
GROUPS: dict[str, str] = {
    "level": "study_level",
    "school": "school_name",
    "status": "registration_status",
    "sponsor": "sponsor_group",
    "gender": "coalesce(gender, 'Unknown')",
    "age_band": "age_band",
    "year_of_study": "cast(year_of_study as varchar)",
    "programme": "programme_name",
    "nationality": "nationality",
    "mode": "study_mode",
}


@dataclass(frozen=True)
class StudentFilter:
    """Which students to count: one school (its org unit ID) and one level, or all."""

    school: str = ""
    level: str = ""

    def where(self) -> tuple[str, list[Any]]:
        """A WHERE clause and its parameters (the latest academic period is always applied)."""
        clauses = [f"period_code = (select max(period_code) from {FACT})"]
        params: list[Any] = []
        if self.school:
            clauses.append("school_id = ?")
            params.append(self.school)
        if self.level:
            clauses.append("study_level = ?")
            params.append(self.level)
        return " and ".join(clauses), params


def headline(db: Path, selected: StudentFilter) -> dict[str, Any]:
    """Counts behind the headline figures, and the median age, for the selection."""
    where, params = selected.where()
    row = fetch(
        db,
        f"""
        select
            count(*),
            count(*) filter (where is_registered),
            count(*) filter (where is_postgraduate),
            count(*) filter (where gender = 'F'),
            count(*) filter (where gender = 'M'),
            count(*) filter (where is_international),
            count(*) filter (where is_repeat_year),
            count(*) filter (where sponsor_group = 'Self-sponsored'),
            median(age),
            max(academic_period)
        from {FACT}
        where {where}
        """,
        params,
    )[0]
    keys = (
        "students", "registered", "postgraduate", "female", "male", "international",
        "repeat_year", "self_sponsored", "median_age", "period",
    )  # fmt: skip
    return dict(zip(keys, row, strict=True))


def counts_by(db: Path, group: str, selected: StudentFilter) -> list[tuple[str, int]]:
    """``(value, students)`` for one of :data:`GROUPS`, largest first."""
    column = GROUPS[group]
    where, params = selected.where()
    rows = fetch(
        db,
        f"""
        select coalesce({column}, 'Not recorded') as value, count(*) as n
        from {FACT}
        where {where}
        group by 1
        order by n desc, value
        """,
        params,
    )
    return [(str(value), int(n)) for value, n in rows]


def counts_by_two(
    db: Path, group: str, split: str, selected: StudentFilter
) -> list[tuple[str, str, int]]:
    """``(group value, split value, students)``, e.g. registration status within each school."""
    a, b = GROUPS[group], GROUPS[split]
    where, params = selected.where()
    rows = fetch(
        db,
        f"""
        select coalesce({a}, 'Not recorded'), coalesce({b}, 'Not recorded'), count(*)
        from {FACT}
        where {where}
        group by 1, 2
        """,
        params,
    )
    return [(str(x), str(y), int(n)) for x, y, n in rows]


def schools(db: Path) -> list[tuple[str, str]]:
    """``(org unit ID, school name)`` of every school with students, for the filter."""
    rows = fetch(
        db,
        f"select distinct school_id, school_name from {FACT} "
        "where school_id is not null order by school_name",
    )
    return [(str(i), str(n)) for i, n in rows]


def data_quality(db: Path) -> dict[str, int]:
    """What cleaning found in the extracts, across every period (for the SIS owners)."""
    raw = fetch(
        db,
        f"""
        select
            count(*),
            count(distinct source_file),
            count(*) filter (where is_birth_year_invalid),
            count(*) filter (where registration_status = 'Not recorded'),
            count(*) filter (where sponsor_group = 'Not recorded'),
            count(*) filter (where school_id is null),
            count(*) filter (where gender is null)
        from {STAGING}
        """,
    )[0]
    merged = fetch(
        db,
        f"select count(*), count(*) filter (where n_source_rows > 1), "
        f"count(*) filter (where statuses_disagree) from {FACT}",
    )[0]
    return {
        "rows_read": raw[0],
        "files": raw[1],
        "invalid_birth_years": raw[2],
        "missing_status": raw[3],
        "missing_sponsor": raw[4],
        "unmapped_school": raw[5],
        "unknown_gender": raw[6],
        "students": merged[0],
        "students_in_several_files": merged[1],
        "conflicting_status": merged[2],
    }
