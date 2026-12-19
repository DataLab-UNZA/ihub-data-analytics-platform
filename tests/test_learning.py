"""Tests for the Learning dashboard (ADR-036), with small invented logs, never real ones."""

from __future__ import annotations

import csv
import json
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.rbac import ROLE_PERMISSIONS, SECOND_FACTOR_PERMISSIONS, Permission, Role
from ihub.learning import analytics
from ihub.learning.extract import RawRow, course_from_filename, read_folder
from ihub.learning.records import (
    Pseudonymiser,
    acting_user_id,
    clean,
    course_titles,
    parse_time,
)
from ihub.learning.source import FolderSource, build_records
from tests.auth_helpers import ADMIN, STAFF, make_harness

HEADER = [
    "Time",
    "User full name",
    "Affected user",
    "Event context",
    "Component",
    "Event name",
    "Description",
    "Origin",
    "IP address",
]
KEY = b"test-key"
IP = "192.0.2.77"
START = datetime(2026, 8, 3, 15, 30)  # a Monday


def name_of(uid: int) -> str:
    return f"Pat Invented{uid}"


def line(
    when: datetime,
    uid: int,
    event: str = "Course viewed",
    *,
    component: str = "System",
    context: str = "Course: CSC 1000 TESTING",
    description: str | None = None,
    origin: str = "web",
) -> list[str]:
    text = description or f"The user with id '{uid}' viewed the course with id '2'."
    stamp = f"{when.day}/{when.month:02d}/{when:%y}, {when:%H:%M}"
    return [stamp, name_of(uid), "-", context, component, event, text, origin, IP]


def write(path: Path, rows: list[list[str]]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        out = csv.writer(handle)
        out.writerow(HEADER)
        out.writerows(rows)


def cohort(learners: int, weeks: int = 3) -> list[list[str]]:
    """Every learner views the course and opens a file once a week."""
    rows = []
    for week in range(weeks):
        for uid in range(100, 100 + learners):
            when = START + timedelta(days=7 * week, minutes=uid)
            rows.append(line(when, uid))
            rows.append(
                line(
                    when,
                    uid,
                    "Course module viewed",
                    component="File",
                    context="File: [PDF] lecture-1-notes",
                    description=f"The user with id '{uid}' viewed the 'resource' activity.",
                )
            )
    return rows


def raw(**values: str) -> RawRow:
    base = dict.fromkeys(HEADER, "") | {"Time": "3/08/26, 15:30"}
    return RawRow("logs_CSC 1000_20261219-1340.csv", "CSC 1000", base | values)


# --- reading and cleaning -------------------------------------------------------------------


def test_the_course_comes_from_the_download_name() -> None:
    assert course_from_filename("logs_CSC 2202_20261219-1340.csv") == "CSC 2202"
    assert course_from_filename("notes.csv") == "notes"


def test_moodle_times_are_day_first_with_a_two_digit_year() -> None:
    assert parse_time("9/12/26, 11:23") == datetime(2026, 12, 9, 11, 23)
    assert parse_time("19/12/2026, 01:05") == datetime(2026, 12, 19, 1, 5)
    assert parse_time("yesterday") is None


def test_the_actor_is_the_first_user_id_and_moodle_itself_is_nobody() -> None:
    assert acting_user_id("The user with id '41' viewed the course with id '2'.") == 41
    both = "The user with id '7' viewed the attempt belonging to the user with id '41'."
    assert acting_user_id(both) == 7
    assert (
        acting_user_id("The user with id '-1' updated the grade for the user with id '41'.") is None
    )
    assert acting_user_id("Nothing here.") is None


def test_a_cleaned_event_holds_no_name_no_address_and_no_description() -> None:
    event = clean(
        raw(
            **{
                "User full name": "Chipo Banda",
                "IP address": IP,
                "Event name": "Course viewed",
                "Description": "The user with id '41' viewed the course with id '2'.",
                "Origin": "web",
            }
        ),
        Pseudonymiser(KEY),
    )
    assert event is not None
    assert event.learner
    text = repr(event)
    assert "Chipo" not in text
    assert "Banda" not in text
    assert IP not in text
    assert "'41'" not in text
    assert "41" not in (event.learner or "")


def test_the_same_person_gets_the_same_hash_only_under_the_same_key() -> None:
    assert Pseudonymiser(KEY)(41) == Pseudonymiser(KEY)(41)
    assert Pseudonymiser(KEY)(41) != Pseudonymiser(KEY)(42)
    assert Pseudonymiser(KEY)(41) != Pseudonymiser(b"another")(41)
    with pytest.raises(ValueError, match="key"):
        Pseudonymiser(b"")


def test_actions_by_moodles_own_jobs_are_not_attributed_to_anyone() -> None:
    event = clean(
        raw(**{"Description": "The user with id '41' updated the event.", "Origin": "cli"}),
        Pseudonymiser(KEY),
    )
    assert event is not None
    assert event.learner is None


def test_course_titles_come_from_the_course_context() -> None:
    rows = [raw(**{"Event context": "Course: CSC 1000 TESTING &amp; MORE"})] * 2
    assert course_titles(rows) == {"CSC 1000": "CSC 1000 TESTING & MORE"}


# --- building the records --------------------------------------------------------------------


def test_a_folder_is_read_cleaned_and_a_bad_file_is_skipped(tmp_path: Path) -> None:
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", cohort(12))
    (tmp_path / "logs_BAD 1_20261219-1340.csv").write_text("a,b\n1,2\n", encoding="utf-8")
    extract = read_folder(tmp_path)
    assert extract.files == ["logs_CSC 1000_20261219-1340.csv"]
    assert "missing column" in extract.skipped[0]
    records = build_records(tmp_path, KEY)
    assert records is not None
    assert len(records.events) == 12 * 3 * 2
    assert build_records(tmp_path / "missing", KEY) is None


def test_a_redownload_does_not_count_twice_but_real_repeats_do(tmp_path: Path) -> None:
    rows = cohort(6, weeks=1)
    rows.append(rows[0])  # the same click twice in one minute is two events
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", rows)
    write(tmp_path / "logs_CSC 1000_20261220-0900.csv", rows)  # the same course, downloaded again
    records = build_records(tmp_path, KEY)
    assert records is not None
    assert len(records.events) == len(rows)
    assert records.duplicates_merged == len(rows)


def test_course_staff_are_set_aside_by_what_they_do(tmp_path: Path) -> None:
    rows = cohort(12)
    rows.append(line(START, 900, "Question created", description="The user with id '900' created."))
    rows.append(line(START, 900))
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", rows)
    records = build_records(tmp_path, KEY)
    assert records is not None
    assert records.staff_accounts == 1
    assert len(records.events) == 12 * 3 * 2


def test_unreadable_times_are_counted_not_guessed(tmp_path: Path) -> None:
    rows = cohort(6, weeks=1)
    rows.append(["not a time", "x", "-", "ctx", "System", "Course viewed", "d", "web", IP])
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", rows)
    records = build_records(tmp_path, KEY)
    assert records is not None
    assert records.rows_unusable == 1


def test_the_folder_source_reloads_only_when_a_file_changes(tmp_path: Path) -> None:
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", cohort(6, weeks=1))
    source = FolderSource(tmp_path, lambda: KEY)
    first = source.load()
    assert source.load() is first
    write(tmp_path / "logs_CSC 2000_20261219-1340.csv", cohort(6, weeks=1))
    assert source.load() is not first


# --- the aggregates --------------------------------------------------------------------------


def dashboard_for(tmp_path: Path, learners: int, **kwargs: str) -> dict:
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", cohort(learners))
    records = build_records(tmp_path, KEY)
    assert records is not None
    return analytics.dashboard(records, analytics.Selection(**kwargs))


def test_small_groups_are_hidden_and_large_ones_shown(tmp_path: Path) -> None:
    few = dashboard_for(tmp_path, 4)
    assert next(k for k in few["kpis"] if k["key"] == "learners")["value"] is None
    many = dashboard_for(tmp_path, 12)
    assert next(k for k in many["kpis"] if k["key"] == "learners")["value"] == 12
    weekly = next(c for c in many["charts"] if c["id"] == "weekly-active")
    assert [row[1] for row in weekly["result"]["rows"]] == [12, 12, 12]


def test_the_dashboard_never_contains_a_name_an_address_or_a_hash(tmp_path: Path) -> None:
    body = dashboard_for(tmp_path, 12)
    text = json.dumps(body)
    assert "Invented" not in text
    assert IP not in text
    records = build_records(tmp_path, KEY)
    assert records is not None
    hashes = {e.learner for e in records.events}
    assert not any(h and h in text for h in hashes)


def test_insights_wait_for_enough_learners_and_then_describe_use(tmp_path: Path) -> None:
    assert dashboard_for(tmp_path, 4)["insights"] == []
    topics = {i["topic"] for i in dashboard_for(tmp_path, 12)["insights"]}
    assert {"Engagement", "Materials", "Retention"} <= topics


def test_a_course_can_be_selected_and_an_unknown_one_is_empty(tmp_path: Path) -> None:
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", cohort(12))
    write(tmp_path / "logs_CSC 2000_20261219-1340.csv", cohort(7, weeks=1))
    records = build_records(tmp_path, KEY)
    assert records is not None
    one = analytics.dashboard(records, analytics.Selection(course="CSC 2000"))
    assert next(k for k in one["kpis"] if k["key"] == "learners")["value"] == 7
    assert {c["code"] for c in one["options"]["courses"]} == {"CSC 1000", "CSC 2000"}
    none = analytics.dashboard(records, analytics.Selection(course="NOPE 0"))
    assert none["charts"] == []
    assert none["coverage"] == ["No activity in this selection."]
    assert analytics.headline(records)["courses"] == 2


def test_quizzes_appear_only_when_there_are_quiz_events(tmp_path: Path) -> None:
    ids = {c["id"] for c in dashboard_for(tmp_path, 12)["charts"]}
    assert "quiz-attempts" not in ids
    rows = cohort(12, weeks=1)
    for uid in range(100, 112):
        for name in ("Quiz attempt started", "Quiz attempt submitted"):
            rows.append(line(START, uid, name, component="Quiz", context="Quiz: Lab"))
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", rows)
    records = build_records(tmp_path, KEY)
    assert records is not None
    charts = {c["id"] for c in analytics.dashboard(records)["charts"]}
    assert "quiz-attempts" in charts


# --- the API ---------------------------------------------------------------------------------


def client_for(folder: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    monkeypatch.setenv("IHUB_LEARNING_LOGS_DIR", str(folder))
    return TestClient(create_app(require_sign_in=False))


def test_without_logs_the_dashboard_is_not_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = client_for(tmp_path / "missing", monkeypatch)
    assert client.get("/api/learning/dashboard").json()["available"] is False
    assert client.get("/api/learning/headline").json()["available"] is False


def test_the_api_serves_the_dashboard_and_refuses_overlong_filters(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write(tmp_path / "logs_CSC 1000_20261219-1340.csv", cohort(12))
    client = client_for(tmp_path, monkeypatch)
    body = client.get("/api/learning/dashboard", params={"course": "CSC 1000"}).json()
    assert body["available"] is True
    assert body["selection"]["course"] == "CSC 1000"
    assert client.get("/api/learning/headline").json()["learners"] == 12
    assert client.get("/api/learning/dashboard", params={"course": "x" * 61}).status_code == 422


def test_only_leadership_roles_may_read_learning_and_it_needs_the_second_step() -> None:
    allowed = {r for r, p in ROLE_PERMISSIONS.items() if Permission.LEARNING_READ in p}
    assert allowed == {Role.UNIT_HEAD, Role.EXECUTIVE, Role.ADMIN}
    assert Permission.LEARNING_READ in SECOND_FACTOR_PERMISSIONS


def test_the_learning_routes_need_the_learning_permission(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder = tmp_path / "logs"
    folder.mkdir()
    write(folder / "logs_CSC 1000_20261219-1340.csv", cohort(12))
    monkeypatch.setenv("IHUB_LEARNING_LOGS_DIR", str(folder))
    h = make_harness(tmp_path)
    app = create_app(auth_service=lambda: h.service, require_sign_in=True)
    assert TestClient(app).get("/api/learning/dashboard").status_code == 401
    member = TestClient(app)
    member.headers["Authorization"] = f"Bearer {h.sign_in_by_email(STAFF).access_token}"
    assert member.get("/api/learning/dashboard").status_code == 403
    admin = TestClient(app)
    admin.headers["Authorization"] = f"Bearer {h.sign_in_by_email(ADMIN).access_token}"
    assert admin.get("/api/learning/dashboard").status_code == 200
