"""Student and Moodle data in the Explore chart builder (ADR-037), with invented records only.

Checks that the module datasets answer like the research ones, that small groups are hidden,
that people are counted but never listed, and that each dataset needs its own permission.
"""

from __future__ import annotations

from collections.abc import Hashable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.learning import records as learning_records
from ihub.learning.explore import LearningTables
from ihub.learning.records import Event
from ihub.learning.source import LearningLogSource, LearningRecords
from ihub.mart import explore
from ihub.mart.explore import AdhocMetric, Filter, QuerySpec
from ihub.students.explore import StudentTables
from ihub.students.records import Enrolment
from ihub.students.source import StudentRecords, StudentRecordsSource
from tests.auth_helpers import ADMIN, STAFF, make_harness
from tests.test_learning import START, cohort, line, write

MONDAY = datetime(2026, 9, 7, 9, 0)


def event(course: str, learner: str, day: int = 0, **kwargs: Any) -> Event:
    values: dict[str, Any] = {
        "course": course,
        "when": MONDAY + timedelta(days=day),
        "learner": learner,
        "event": "Course module viewed",
        "kind": "Files",
        "resource": "Week 1 notes",
        "interaction": False,
        "staff_marker": False,
        "fingerprint": "",
    }
    values.update(kwargs)
    return Event(**values)


def moodle_events() -> list[Event]:
    """Eight learners in CSC 1000 (quizzes too), three in LIS 2000."""
    events = [event("CSC 1000", f"a{i}", day=i % 2) for i in range(8)]
    events += [
        event("CSC 1000", f"a{i}", event="Quiz attempt started", kind="Quizzes", interaction=True)
        for i in range(8)
    ]
    events += [
        event("CSC 1000", f"a{i}", event="Quiz attempt submitted", kind="Quizzes", interaction=True)
        for i in range(6)
    ]
    events += [event("LIS 2000", f"b{i}") for i in range(3)]
    return events


class FakeLogs(LearningLogSource):
    def __init__(self, events: list[Event] | None) -> None:
        self.events = events

    def load(self) -> LearningRecords | None:
        if self.events is None:
            return None
        titles = {"CSC 1000": "Testing", "LIS 2000": "Libraries"}
        return LearningRecords(events=tuple(self.events), course_titles=titles)

    def version(self) -> Hashable:
        return len(self.events or ())


def enrolment(student: str, school: str, gender: str = "Female", **kwargs: Any) -> Enrolment:
    values: dict[str, Any] = {
        "anon_id": student,
        "academic_year": "2025/26",
        "school": school,
        "programme": "Bachelor of Testing",
        "level": "Undergraduate",
        "major": None,
        "year_of_study": 2,
        "gender": gender,
        "age": 21,
        "status": "Registered",
        "sponsor": "Self",
        "sponsor_group": "Self-sponsored",
        "nationality": "Zambia",
        "international": False,
        "mode": "Full time",
        "outcome": "Not recorded",
        "file_order": 0,
    }
    values.update(kwargs)
    return Enrolment(**values)


def enrolments() -> list[Enrolment]:
    """Twelve in Natural Sciences (half female), seven in Law, two in Medicine."""
    out = [
        enrolment(f"n{i}", "School of Natural Sciences", "Female" if i % 2 else "Male")
        for i in range(12)
    ]
    out += [enrolment(f"l{i}", "School of Law") for i in range(7)]
    out += [enrolment(f"m{i}", "School of Medicine") for i in range(2)]
    return out


class FakeStudents(StudentRecordsSource):
    def __init__(self, items: list[Enrolment] | None) -> None:
        self.items = items

    def load(self) -> StudentRecords | None:
        return None if self.items is None else StudentRecords(enrolments=tuple(self.items))

    def version(self) -> Hashable:
        return len(self.items or ())


@pytest.fixture
def connectors() -> dict[str, explore.Connector]:
    logs = FakeLogs(moodle_events())
    students = FakeStudents(enrolments())
    return {"learning": LearningTables(lambda: logs), "students": StudentTables(lambda: students)}


def run(spec: QuerySpec, connectors: dict[str, explore.Connector]) -> explore.QueryResult:
    return explore.run_query(Path("unused.duckdb"), spec, None, connectors)


def test_the_module_datasets_are_registered_after_the_research_ones() -> None:
    names = [ds.name for ds in explore.all_datasets()]
    assert names[: len(explore.DATASETS)] == list(explore.DATASETS)
    assert {"moodle_activity", "student_enrolment"} <= set(names)
    assert explore.dataset("moodle_activity").permission == "learning:read"
    assert explore.dataset("student_enrolment").permission == "students:read"


def test_the_quiz_measures_use_the_event_names_the_logs_use() -> None:
    metric = explore.dataset("moodle_activity").metric("quiz_completion")
    assert learning_records.QUIZ_STARTED in metric.expr
    assert learning_records.QUIZ_SUBMITTED in metric.expr


def test_active_learners_by_course_hide_a_small_course(connectors: dict[str, Any]) -> None:
    spec = QuerySpec(
        "moodle_activity", ["learners", "events"], ["course"], order_by="c0", order_desc=False
    )
    result = run(spec, connectors)
    assert [c.label for c in result.columns] == ["Course", "Active learners", "Events"]
    assert result.rows == [["CSC 1000", 8, 22], ["LIS 2000", None, None]]
    assert result.extra["suppressed"] == 1


def test_quiz_completion_and_weekday_order(connectors: dict[str, Any]) -> None:
    total = run(QuerySpec("moodle_activity", ["quiz_completion", "learners"]), connectors)
    assert total.rows == [[0.75, 11]]
    days = run(
        QuerySpec("moodle_activity", ["events"], ["weekday"], order_by="c0", order_desc=False),
        connectors,
    )
    assert [row[0] for row in days.rows] == ["Monday", "Tuesday"]


def test_filters_narrow_the_moodle_data(connectors: dict[str, Any]) -> None:
    spec = QuerySpec(
        "moodle_activity", ["events"], ["kind"], filters=[Filter("course", "==", "CSC 1000")]
    )
    assert dict(map(tuple, run(spec, connectors).rows)) == {"Quizzes": 14, "Files": 8}


def test_people_data_is_counted_never_listed(connectors: dict[str, Any]) -> None:
    with pytest.raises(ValueError, match="Unknown column"):
        run(QuerySpec("moodle_activity", ["events"], ["learner"]), connectors)
    with pytest.raises(ValueError, match="listed measures"):
        run(QuerySpec("moodle_activity", [AdhocMetric("COUNT", "course")]), connectors)
    with pytest.raises(ValueError, match="individual rows"):
        explore.samples(Path("x"), QuerySpec("moodle_activity", ["events"]), None, connectors)
    with pytest.raises(ValueError, match="needs at least one measure"):
        run(QuerySpec("student_enrolment", groupby=["school"]), connectors)


def test_students_by_school_with_shares_hidden_for_small_groups(
    connectors: dict[str, Any],
) -> None:
    spec = QuerySpec(
        "student_enrolment",
        ["students", "female_share"],
        ["school"],
        order_by="c0",
        order_desc=False,
    )
    rows = run(spec, connectors).rows
    assert rows == [
        ["School of Law", 7, None],  # 7 students: counted, but too few for a share
        ["School of Medicine", None, None],  # 2 students: hidden
        ["School of Natural Sciences", 12, 0.5],
    ]


def test_filter_values_of_people_data_leave_out_small_groups(connectors: dict[str, Any]) -> None:
    schools = explore.column_values(Path("x"), "student_enrolment", "school", connectors=connectors)
    assert set(schools) == {"School of Natural Sciences", "School of Law"}


def test_no_data_loaded_is_a_clear_400_not_an_error() -> None:
    empty = {"learning": LearningTables(lambda: FakeLogs(None))}
    with pytest.raises(ValueError, match="No data is loaded"):
        run(QuerySpec("moodle_activity", ["events"]), empty)


def test_a_saved_chart_may_use_a_module_dataset() -> None:
    from ihub.workspace.service import WorkspaceService

    params = {"dataset": "moodle_activity", "metrics": ["learners"], "groupby": ["week"]}
    assert WorkspaceService._check_chart("bar", params, {}) == "moodle_activity"  # pyright: ignore[reportPrivateUsage]


def moodle_folder(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, files: bool = True) -> None:
    """Invented Moodle downloads: eight learners in CSC 1000, three in LIS 2000."""
    folder = tmp_path / "logs"
    folder.mkdir()
    if files:
        write(folder / "logs_CSC 1000_20261219-1340.csv", cohort(8, weeks=1))
        small = [line(START, uid, context="Course: LIS 2000 LIBRARIES") for uid in range(200, 203)]
        write(folder / "logs_LIS 2000_20261219-1340.csv", small)
    monkeypatch.setenv("IHUB_LEARNING_LOGS_DIR", str(folder))


QUERY = {
    "dataset": "moodle_activity",
    "metrics": ["learners"],
    "groupby": ["course"],
    "order_by": "c0",
    "order_desc": False,
}


def test_the_api_checks_each_dataset_permission(
    tmp_path: Path, insights_db: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    moodle_folder(tmp_path, monkeypatch)
    h = make_harness(tmp_path)
    students = FakeStudents(enrolments())
    app = create_app(
        lambda: insights_db,
        auth_service=lambda: h.service,
        require_sign_in=True,
        student_records=lambda: students,
    )
    member, admin = TestClient(app), TestClient(app)
    member.headers["Authorization"] = f"Bearer {h.sign_in_by_email(STAFF).access_token}"
    admin.headers["Authorization"] = f"Bearer {h.sign_in_by_email(ADMIN).access_token}"

    names = {d["name"] for d in member.get("/api/explore/datasets").json()}
    assert "publications" in names
    assert "moodle_activity" not in names
    modules = {m["key"]: m for m in member.get("/api/explore/modules").json()}
    assert modules["research"]["allowed"]
    assert not modules["learning"]["allowed"]
    assert member.post("/api/explore/query", json=QUERY).status_code == 403
    path = "/api/explore/datasets/moodle_activity/values/course"
    assert member.get(path).status_code == 403

    listed = admin.get("/api/explore/datasets").json()
    assert {"moodle_activity", "student_enrolment"} <= {d["name"] for d in listed}
    assert all("expr" not in c for d in listed for c in d["columns"])
    modules = {m["key"]: m for m in admin.get("/api/explore/modules").json()}
    assert modules["learning"] == {
        "key": "learning",
        "label": "Learning (Moodle)",
        "source": "Moodle course activity logs",
        "allowed": True,
        "available": True,
        "datasets": ["moodle_activity"],
    }
    assert modules["students"]["available"]
    body = admin.post("/api/explore/query", json=QUERY).json()
    assert body["rows"] == [["CSC 1000", 8], ["LIS 2000", None]]
    assert body["suppressed"] == 1
    assert admin.get(path).json() == ["CSC 1000"]  # the small course is not offered
    assert admin.post("/api/explore/samples", json=QUERY).status_code == 400
    # The research datasets answer as before, with nothing suppressed.
    research = {"dataset": "publications", "metrics": ["count"], "groupby": ["year"]}
    assert admin.post("/api/explore/query", json=research).json()["suppressed"] == 0


def test_without_moodle_logs_the_module_says_so(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    moodle_folder(tmp_path, monkeypatch, files=False)
    client = TestClient(create_app(require_sign_in=False))
    modules = {m["key"]: m for m in client.get("/api/explore/modules").json()}
    assert modules["learning"]["allowed"]
    assert not modules["learning"]["available"]
    response = client.post("/api/explore/query", json=QUERY)
    assert response.status_code == 400
    assert "No data is loaded" in response.json()["detail"]
