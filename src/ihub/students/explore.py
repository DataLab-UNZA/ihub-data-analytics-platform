"""Student records in the Explore chart builder (ADR-022, ADR-037).

The cleaned enrolments of :mod:`ihub.students.source` become one in-memory table,
``enrolments``. The anonymised student id is only counted and is never a column a request can
name; exact age and birth year are not loaded (only an age band). The dataset is sensitive,
so groups of fewer than five students have their measures hidden.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import Final

from ihub.mart import explore
from ihub.mart.explore import Column, Dataset, Metric
from ihub.mart.memory_tables import MemoryTables, Table
from ihub.students.analytics import AGE_BANDS, age_band
from ihub.students.records import NOT_RECORDED, reference_year
from ihub.students.source import StudentRecordsProvider

SOURCE: Final = "students"
ENROLMENTS = Table(
    "enrolments",
    (
        ("student", "VARCHAR"),
        ("year", "INTEGER"),
        ("academic_year", "VARCHAR"),
        ("school", "VARCHAR"),
        ("programme", "VARCHAR"),
        ("level", "VARCHAR"),
        ("major", "VARCHAR"),
        ("year_of_study", "INTEGER"),
        ("gender", "VARCHAR"),
        ("age_band", "VARCHAR"),
        ("age_order", "INTEGER"),
        ("status", "VARCHAR"),
        ("sponsor_group", "VARCHAR"),
        ("nationality", "VARCHAR"),
        ("international", "BOOLEAN"),
        ("mode", "VARCHAR"),
        ("outcome", "VARCHAR"),
    ),
    (),
)
_BAND_ORDER = {name: index for index, (name, _, _) in enumerate(AGE_BANDS)}


ENROLMENT = Dataset(
    name="student_enrolment",
    label="Student enrolment",
    description=(
        "Students on each programme from the anonymised student records extract: school, "
        "level, gender, age band, sponsor, nationality and status. Students are counted, "
        "never listed."
    ),
    from_sql="enrolments e",
    columns=(
        Column("year", "Year", "year", "e.year", description="The year the academic year starts."),
        Column("academic_year", "Academic year", "string", "e.academic_year"),
        Column("school", "School", "string", "e.school"),
        Column("level", "Level of study", "string", "e.level"),
        Column("programme", "Programme", "string", "e.programme"),
        Column("major", "Major", "string", "COALESCE(e.major, 'Not recorded')"),
        Column("year_of_study", "Year of study", "number", "e.year_of_study"),
        Column("gender", "Gender", "string", "e.gender"),
        Column(
            "age_band",
            "Age band",
            "string",
            "COALESCE(e.age_band, 'Not recorded')",
            sort_expr="COALESCE(e.age_order, 99)",
        ),
        Column("status", "Registration status", "string", "e.status"),
        Column("sponsor_group", "Sponsor", "string", "e.sponsor_group"),
        Column("nationality", "Nationality", "string", "e.nationality"),
        Column("international", "International student", "boolean", "e.international"),
        Column("mode", "Mode of study", "string", "e.mode"),
        Column("outcome", "Outcome", "string", "e.outcome"),
    ),
    metrics=(
        Metric("students", "Students", "COUNT(DISTINCT e.student)"),
        Metric(
            "female_share",
            "Female share",
            "AVG(CASE WHEN e.gender = 'Female' THEN 1.0 WHEN e.gender = 'Male' THEN 0.0 END)",
            "percent",
            description="Among students whose gender is recorded.",
        ),
        Metric(
            "international_share",
            "International share",
            "AVG(CASE WHEN e.international THEN 1.0 WHEN NOT e.international THEN 0.0 END)",
            "percent",
            description="Among students whose nationality is recorded.",
        ),
        Metric(
            "registered_share",
            "Registered share",
            "AVG(CASE WHEN e.status = 'Registered' THEN 1.0 ELSE 0.0 END)",
            "percent",
        ),
        Metric(
            "government_sponsored_share",
            "Government-sponsored share",
            "AVG(CASE WHEN e.sponsor_group = 'Government (GRZ)' THEN 1.0 ELSE 0.0 END)",
            "percent",
        ),
        Metric(
            "self_sponsored_share",
            "Self-sponsored share",
            "AVG(CASE WHEN e.sponsor_group = 'Self-sponsored' THEN 1.0 ELSE 0.0 END)",
            "percent",
        ),
        Metric("programmes", "Programmes", "COUNT(DISTINCT e.programme)"),
        Metric("average_year_of_study", "Average year of study", "AVG(e.year_of_study)", "decimal"),
    ),
    module="students",
    permission="students:read",
    source=SOURCE,
    sensitive=True,
    people_metric="students",
)
DATASETS: tuple[Dataset, ...] = (ENROLMENT,)
explore.register(*DATASETS)


class StudentTables(MemoryTables):
    """The ``enrolments`` table, built from the student records and rebuilt when they change."""

    def __init__(self, records: StudentRecordsProvider) -> None:
        super().__init__()
        self._records = records

    def version(self) -> Hashable:
        """The version of the records the tables are built from."""
        source = self._records()
        return source.version() if source else None

    def tables(self) -> Sequence[Table] | None:
        """The table of the current records, or None when there are none."""
        source = self._records()
        records = source.load() if source else None
        if records is None or not records.enrolments:
            return None
        rows = []
        for item in records.enrolments:
            band = age_band(item.age)
            rows.append(
                (
                    item.anon_id,
                    reference_year(item.academic_year),
                    item.academic_year,
                    item.school,
                    item.programme,
                    item.level,
                    item.major,
                    item.year_of_study,
                    item.gender,
                    band,
                    _BAND_ORDER.get(band) if band else None,
                    item.status,
                    item.sponsor_group,
                    item.nationality or NOT_RECORDED,
                    item.international,
                    item.mode,
                    item.outcome,
                )
            )
        return (Table(ENROLMENTS.name, ENROLMENTS.columns, rows),)
