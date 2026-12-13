"""Tests for the student dashboard (ADR-022), with small invented extracts, never real ones."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from ihub.api.app import create_app
from ihub.auth.rbac import ROLE_PERMISSIONS, Permission, Role
from ihub.students import analytics
from ihub.students.extract import RawRow, read_folder
from ihub.students.records import (
    DIPLOMA,
    DOCTORATE,
    MASTERS,
    NOT_RECORDED,
    UNDERGRADUATE,
    academic_year_label,
    clean,
    deduplicate,
    level_for_programme,
    nationality_label,
    school_for_code,
    sponsor_group,
    tidy_name,
)
from ihub.students.source import FolderSource, build_records
from tests.auth_helpers import ADMIN, STAFF, make_harness

HEADER = (
    "AnonId",
    "BirthYear",
    "Gender",
    "Academic Year",
    "Year Of Study",
    "School",
    "Program",
    "MajorDescription",
    "MinorDescription",
    "Status",
    "Sponsor",
    "Nationality",
    "Comment",
    "Category",
    "Mode",
)


def row(
    anon_id: str,
    *,
    birth: float | None = 1995.0,
    gender: str = "M",
    year: str = "1st Year",
    school: str = "NAT.SCIENCE",
    programme: str = "MASTER OF SCIENCE - NS",
    status: str | None = "Registered",
    sponsor: str | None = "SELF-SPONSORED",
    nationality: str = "ZAMBIAN",
    mode: str = "FULL-TIME",
) -> tuple[object, ...]:
    return (
        anon_id,
        birth,
        gender,
        20251.0,
        year,
        school,
        programme,
        "CHEMISTRY",
        None,
        status,
        sponsor,
        nationality,
        "NO COMMENT",
        "REGULAR",
        mode,
    )


def workbook(path: Path, rows: list[tuple[object, ...]], header: tuple[str, ...] = HEADER) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.append(header)
    for values in rows:
        sheet.append(values)
    sheet.append((None,) * len(header))  # a blank row, as the SIS exports have
    book.save(path)
    return path


def raw(values: tuple[object, ...], order: int = 0) -> RawRow:
    return RawRow(file="x.xlsx", file_order=order, values=dict(zip(HEADER, values, strict=True)))


def cohort(prefix: str, count: int, **kwargs: object) -> list[tuple[object, ...]]:
    return [row(f"{prefix}{n:03d}", **kwargs) for n in range(count)]  # type: ignore[arg-type]


# --- cleaning (staging) ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("programme", "level"),
    [
        ("BACHELOR OF COMPUTER SCIENCE", UNDERGRADUATE),
        ("POSTGRADUATE DIPLOMA  - HSS", DIPLOMA),
        ("DOCTOR OF PHILOSOPHY - NS", DOCTORATE),
        ("Master of Medicine in Paediatrics", MASTERS),
        ("Two Year Taught Master of Laws", MASTERS),
        ("Certificate in Something", "Other"),
    ],
)
def test_the_level_comes_from_the_programme_name(programme: str, level: str) -> None:
    assert level_for_programme(programme) == level


def test_values_are_normalised_and_grouped() -> None:
    assert school_for_code("NAT.SCIENCE") == "School of Natural and Applied Sciences"
    assert school_for_code("NEW.SCHOOL") == "NEW.SCHOOL"  # kept, not dropped
    assert academic_year_label(20251.0) == "2025, semester 1"
    assert tidy_name("MASTER OF ENGINEERING - MENG") == "Master of Engineering – MENG"
    assert sponsor_group("GRZ - 75 PERCENT") == "Government (GRZ)"
    assert sponsor_group("TUITION WAIVER(STAFF)") == "Tuition waiver"
    assert sponsor_group(None) == NOT_RECORDED
    assert nationality_label("MALAWIAN") == ("Malawi", True)
    assert nationality_label("ZAMBIAN") == ("Zambia", False)
    assert nationality_label(None) == (NOT_RECORDED, None)


def test_a_row_is_cleaned_with_age_gender_and_status() -> None:
    item = clean(raw(row("S1", birth=1995.0, gender="f", status="Awaiting Payment")))
    assert item is not None
    assert (item.age, item.gender, item.status) == (30, "Female", "Awaiting payment")
    assert (item.year_of_study, item.level) == (1, MASTERS)


def test_an_implausible_birth_year_gives_no_age() -> None:
    for birth in (2.0, 2015.0, None):
        item = clean(raw(row("S1", birth=birth)))
        assert item is not None and item.age is None


def test_a_row_without_a_student_or_programme_is_unusable() -> None:
    assert clean(raw(row("", programme="X"))) is None


# --- de-duplication (intermediate) -----------------------------------------------------------


def test_the_record_furthest_along_registration_wins() -> None:
    earlier = clean(raw(row("S1", status="Registered"), order=1))
    later = clean(raw(row("S1", status="Awaiting Payment"), order=2))
    assert earlier and later
    assert deduplicate([later, earlier]) == [earlier]


def test_between_equal_records_the_later_file_wins_even_with_a_new_programme() -> None:
    old = clean(raw(row("S1", programme="POSTGRADUATE DIPLOMA-NS"), order=0))
    new = clean(raw(row("S1", programme="MASTER OF SCIENCE - NS"), order=1))
    assert old and new
    assert deduplicate([old, new]) == [new]


def test_a_student_in_two_schools_is_two_enrolments() -> None:
    a = clean(raw(row("S1", school="NAT.SCIENCE")))
    b = clean(raw(row("S1", school="MEDICINE")))
    assert a and b
    assert len(deduplicate([a, b])) == 2


# --- reading the folder (raw) ----------------------------------------------------------------


def test_the_folder_is_read_and_a_bad_file_is_skipped(tmp_path: Path) -> None:
    workbook(tmp_path / "a.xlsx", [row("S1"), row("S2")])
    workbook(tmp_path / "b.xlsx", [("x",)], header=("Something else",))
    extract = read_folder(tmp_path)
    assert extract.files == ["a.xlsx"] and len(extract.rows) == 2
    assert extract.skipped and "missing the columns" in extract.skipped[0]


def test_records_merge_repeats_across_files(tmp_path: Path) -> None:
    workbook(tmp_path / "a.xlsx", [row("S1", status="Awaiting Payment"), row("S2")])
    workbook(tmp_path / "b.xlsx", [row("S1", status="Registered")])
    records = build_records(tmp_path)
    assert records is not None
    assert (records.rows_read, len(records.enrolments), records.duplicates_merged) == (3, 2, 1)
    assert {i.status for i in records.enrolments} == {"Registered"}


def test_the_folder_source_reloads_when_a_file_changes(tmp_path: Path) -> None:
    source = FolderSource(tmp_path)
    assert source.load() is None
    workbook(tmp_path / "a.xlsx", [row("S1")])
    first = source.load()
    assert first is not None and len(first.enrolments) == 1
    workbook(tmp_path / "a.xlsx", [row("S1"), row("S2")])
    second = source.load()
    assert second is not None and len(second.enrolments) == 2


# --- aggregates (mart) -----------------------------------------------------------------------


def records_from(tmp_path: Path, rows: list[tuple[object, ...]]):  # noqa: ANN201
    workbook(tmp_path / "a.xlsx", rows)
    records = build_records(tmp_path)
    assert records is not None
    return records


def test_small_counts_are_suppressed_and_small_shares_withheld() -> None:
    assert analytics.shown(0) == 0
    assert analytics.shown(4) is None
    assert analytics.shown(5) == 5
    assert analytics.share(3, 9) is None
    assert analytics.share(5, 10) == 0.5
    assert analytics.share(1, 846) is None  # a share must not give a small count back
    assert analytics.share(0, 846) == 0.0


def test_the_dashboard_has_kpis_charts_and_insights(tmp_path: Path) -> None:
    rows = (
        cohort("A", 20, gender="F", status="Registered", sponsor="GRZ FULLY SPONSORED")
        + cohort("B", 20, gender="M", status="Awaiting Payment", school="MEDICINE")
        + cohort("C", 12, nationality="MALAWIAN", programme="DOCTOR OF PHILOSOPHY - NS")
        + cohort("D", 3, school="LAW")  # a small school: its counts must be hidden
    )
    body = analytics.dashboard(records_from(tmp_path, rows))
    kpis = {k["key"]: k["value"] for k in body["kpis"]}
    assert kpis["students"] == 55
    assert kpis["female"] == round(20 / 55, 4)
    assert kpis["international"] == round(12 / 55, 4)
    charts = {c["id"]: c for c in body["charts"]}
    school_rows = charts["school-level"]["result"]["rows"]
    assert ["School of Law", MASTERS, None] in school_rows  # 3 students: suppressed
    assert charts["school-level"]["result"]["suppressed"] >= 1
    topics = {i["topic"] for i in body["insights"]}
    assert {"Registration", "Equity", "Reach"} <= topics
    assert body["options"]["levels"] == [MASTERS, DOCTORATE]


def test_a_selection_narrows_every_figure(tmp_path: Path) -> None:
    rows = cohort("A", 20) + cohort("B", 15, school="MEDICINE")
    records = records_from(tmp_path, rows)
    body = analytics.dashboard(records, analytics.Selection(school="School of Medicine"))
    assert {k["key"]: k["value"] for k in body["kpis"]}["students"] == 15
    assert body["options"]["schools"] == [
        "School of Medicine",
        "School of Natural and Applied Sciences",
    ]


def test_the_coverage_note_warns_when_undergraduates_are_one_programme(tmp_path: Path) -> None:
    rows = cohort("U", 10, programme="BACHELOR OF COMPUTER SCIENCE") + cohort("M", 10)
    body = analytics.dashboard(records_from(tmp_path, rows))
    assert any("cannot be compared university-wide" in note for note in body["coverage"])


def test_nothing_identifying_leaves_the_aggregates(tmp_path: Path) -> None:
    body = analytics.dashboard(records_from(tmp_path, cohort("SECRET", 12, birth=1987.0)))
    text = str(body)
    assert "SECRET" not in text and "1987" not in text


# --- the API ---------------------------------------------------------------------------------


def client_for(folder: Path) -> TestClient:
    return TestClient(
        create_app(require_sign_in=False, student_records=lambda: FolderSource(folder))
    )


def test_without_an_extract_the_dashboard_is_not_available(tmp_path: Path) -> None:
    client = client_for(tmp_path / "missing")
    assert client.get("/api/students/dashboard").json()["available"] is False
    assert client.get("/api/students/headline").json()["available"] is False


def test_the_api_serves_the_dashboard_and_headline(tmp_path: Path) -> None:
    workbook(tmp_path / "a.xlsx", cohort("A", 12) + cohort("B", 12, school="MEDICINE"))
    client = client_for(tmp_path)
    body = client.get("/api/students/dashboard", params={"school": "School of Medicine"}).json()
    assert body["available"] is True and body["selection"]["school"] == "School of Medicine"
    assert client.get("/api/students/headline").json()["students"] == 24


def test_the_filters_refuse_overlong_values(tmp_path: Path) -> None:
    client = client_for(tmp_path)
    assert client.get("/api/students/dashboard", params={"school": "x" * 121}).status_code == 422


def test_only_leadership_roles_may_read_students() -> None:
    allowed = {r for r, p in ROLE_PERMISSIONS.items() if Permission.STUDENTS_READ in p}
    assert allowed == {Role.UNIT_HEAD, Role.EXECUTIVE, Role.ADMIN}


def test_the_student_routes_need_the_students_permission(tmp_path: Path) -> None:
    workbook(tmp_path / "a.xlsx", cohort("A", 12))
    h = make_harness(tmp_path)
    app = create_app(
        auth_service=lambda: h.service,
        require_sign_in=True,
        student_records=lambda: FolderSource(tmp_path),
    )
    anonymous = TestClient(app)
    assert anonymous.get("/api/students/dashboard").status_code == 401
    member = TestClient(app)
    member.headers["Authorization"] = f"Bearer {h.sign_in_by_email(STAFF).access_token}"
    assert member.get("/api/students/dashboard").status_code == 403
    admin = TestClient(app)
    admin.headers["Authorization"] = f"Bearer {h.sign_in_by_email(ADMIN).access_token}"
    assert admin.get("/api/students/dashboard").status_code == 200
