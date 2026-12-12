"""Anonymised student records (ADR-022): connector, dbt models, privacy rules and the API.

Uses made-up extracts written in the test; never real student data.
"""

from __future__ import annotations

import json
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook

from ihub.api.app import create_app
from ihub.connectors.unza_sis import UnzaSisConnector
from ihub.mart.students import StudentFilter
from ihub.students.__main__ import build, load
from ihub.students.summary import MIN_COUNT, breakdown, hidden, share, summary
from tests.auth_helpers import ADMIN, STAFF, make_harness

HEADINGS = [
    "AnonId", "BirthYear", "Gender", "Academic Year", "Year Of Study", "School", "Program",
    "MajorDescription", "MinorDescription", "Status", "Sponsor", "Nationality", "Comment",
    "Category", "Mode",
]  # fmt: skip


def row(anon: str, **values: object) -> list[object]:
    base = {
        "AnonId": anon, "BirthYear": 1995.0, "Gender": "M", "Academic Year": 20251.0,
        "Year Of Study": "1st Year", "School": "NAT.SCIENCE",
        "Program": "MASTER OF SCIENCE - NS", "MajorDescription": "CHEMISTRY - TAUGHT",
        "MinorDescription": None, "Status": "Registered", "Sponsor": "SELF-SPONSORED",
        "Nationality": "ZAMBIAN", "Comment": "NO COMMENT", "Category": "REGULAR",
        "Mode": "FULL-TIME",
    }  # fmt: skip
    base.update(values)
    return [base[h] for h in HEADINGS]


def write_extract(path: Path, rows: list[list[object]]) -> Path:
    book = Workbook()
    sheet = book.active
    sheet.append(HEADINGS)
    for values in rows:
        sheet.append(values)
    sheet.append([None] * len(HEADINGS))  # an empty row is skipped
    book.save(path)
    return path


@pytest.fixture(scope="module")
def extracts(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two overlapping extracts: 30 postgraduates and 10 undergraduates, plus odd values."""
    folder = tmp_path_factory.mktemp("sis")
    big = [row(f"STU{i:03}", Gender="f" if i % 2 else "M") for i in range(30)]
    big.append(row("STU900", BirthYear=2.0, Status=None, Sponsor=None))  # impossible birth year
    big.append(row("STU901", Nationality="MALAWIAN"))  # one international student only
    big.append(row("STU902", Program="DOCTOR OF PHILOSOPHY - NS", School="H.S.S."))
    write_extract(folder / "postgraduates.xlsx", big)
    small = [row("STU000", Status="Awaiting Payment")]  # also in the big file, as Registered
    small += [
        row(f"STU5{i:02}", Program="BACHELOR OF COMPUTER SCIENCE", Status="Awaiting Payment",
            Sponsor="GRZ FULLY SPONSORED", BirthYear=2003.0)
        for i in range(10)
    ]  # fmt: skip
    write_extract(folder / "undergraduates.xlsx", small)
    return folder


@pytest.fixture(scope="module")
def students_db(extracts: Path, tmp_path_factory: pytest.TempPathFactory) -> Path:
    db = tmp_path_factory.mktemp("private") / "students.duckdb"
    assert load(extracts, db) == 44
    assert build(db)
    return db


def test_the_connector_reads_every_row_unchanged_with_its_file_and_row(extracts: Path) -> None:
    records = list(UnzaSisConnector(folder=extracts).fetch())
    assert len(records) == 44  # the empty rows are skipped
    first = next(r for r in records if r.payload["_file"] == "postgraduates.xlsx")
    assert first.source == "unza_sis"
    assert first.payload["AnonId"] == "STU000"
    assert first.payload["Gender"] == "M"
    assert first.payload["_row"] == 2
    assert len({r.record_id for r in records}) == 44


def test_a_missing_folder_gives_no_records(tmp_path: Path) -> None:
    assert list(UnzaSisConnector(folder=tmp_path / "absent").fetch()) == []


def test_one_row_per_student_with_the_most_advanced_status(students_db: Path) -> None:
    with duckdb.connect(str(students_db), read_only=True) as con:
        total, distinct = con.execute(
            "select count(*), count(distinct anon_id) from marts.fact_student_enrolment"
        ).fetchone()
        status, n_rows = con.execute(
            "select registration_status, n_source_rows from marts.fact_student_enrolment "
            "where anon_id = 'STU000'"
        ).fetchone()
    assert total == distinct == 43
    assert (status, n_rows) == ("Registered", 2)


def test_cleaning_fixes_codes_and_flags_impossible_values(students_db: Path) -> None:
    with duckdb.connect(str(students_db), read_only=True) as con:
        genders = {
            g
            for (g,) in con.execute(
                "select distinct gender from marts.fact_student_enrolment"
            ).fetchall()
        }
        odd = con.execute(
            "select birth_year, is_birth_year_invalid, registration_status, sponsor_group "
            "from marts.fact_student_enrolment where anon_id = 'STU900'"
        ).fetchone()
        levels = dict(con.execute(
            "select study_level, count(*) from marts.fact_student_enrolment group by 1"
        ).fetchall())  # fmt: skip
        school = con.execute(
            "select school_name from marts.fact_student_enrolment where anon_id = 'STU902'"
        ).fetchone()[0]
        major = con.execute(
            "select distinct major_name from marts.fact_student_enrolment where anon_id = 'STU001'"
        ).fetchone()[0]
    assert genders == {"M", "F"}
    assert odd == (None, True, "Not recorded", "Not recorded")
    assert levels == {"Masters": 32, "Doctorate": 1, "Undergraduate": 10}
    assert school == "School of Humanities and Social Sciences"
    assert major == "CHEMISTRY TAUGHT"


def test_small_counts_are_hidden_and_small_groups_merged() -> None:
    assert hidden(3) is None and hidden(0) == 0 and hidden(MIN_COUNT) == MIN_COUNT
    assert share(3, 100) is None and share(10, 100) == 0.1 and share(2, 4) is None
    items = breakdown([("A", 20), ("B", 6), ("C", 2), ("D", 1)], 29)
    assert [i["label"] for i in items] == ["A", "B", "Other (groups under 5)"]
    assert items[-1] == {"label": "Other (groups under 5)", "count": None, "share": None,
                         "suppressed": True}  # fmt: skip


def test_the_summary_holds_totals_only(students_db: Path) -> None:
    data = summary(students_db, StudentFilter())
    head = data["headline"]
    assert data["period"] == "2025 semester 1"
    assert head["students"] == 43
    assert head["registered"] == 32
    # One Malawian student: the share of international students is hidden.
    assert head["international_share"] is None
    assert all(item["count"] is None for item in data["nationalities"])
    assert data["quality"]["students_in_several_files"] == 1
    assert data["quality"]["invalid_birth_years"] == 1
    assert data["insights"]
    text = json.dumps(data)
    assert "STU0" not in text and "STU9" not in text  # no student identifier leaves


def test_a_school_filter_hides_a_school_of_one(students_db: Path) -> None:
    hss = summary(students_db, StudentFilter(school="unza/humanities-and-social-sciences"))
    assert hss["headline"]["students"] is None
    assert hss["headline"]["median_age"] is None


def test_the_route_needs_students_read_and_the_private_database(
    tmp_path: Path, students_db: Path, insights_db: Path
) -> None:
    h = make_harness(tmp_path)
    app = create_app(
        lambda: insights_db, auth_service=lambda: h.service, students_db=lambda: students_db
    )
    client = TestClient(app)

    def token(address: str) -> dict[str, str]:
        client.post("/api/auth/email/request", json={"email": address})
        body = client.post(
            "/api/auth/email/verify", json={"email": address, "code": h.email.last_code}
        ).json()
        h.clock.advance(seconds=31)
        return {"Authorization": f"Bearer {body['access_token']}"}

    assert client.get("/api/students/summary").status_code == 401
    assert client.get("/api/students/summary", headers=token(STAFF)).status_code == 403
    admin = token(ADMIN)
    assert client.get("/api/students/summary", headers=admin).json()["headline"]["students"] == 43
    assert client.get("/api/students/summary?level=Nonsense", headers=admin).status_code == 400

    missing = create_app(
        lambda: insights_db, require_sign_in=False, students_db=lambda: tmp_path / "none.duckdb"
    )
    body = TestClient(missing).get("/api/students/summary").json()
    assert body["available"] is False and "ihub.students" in body["reason"]
