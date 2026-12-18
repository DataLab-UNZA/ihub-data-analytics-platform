"""Object-level access over HTTP: nobody reaches another person's things by their id (M6).

Guessing or copying an id (insecure direct object reference, parameter tampering) must not
let one user read or change another's private dashboard, chart, quarterly record, session or
profile. Oversight permissions (administrators, executives) work only after the second
sign-in step (ADR-031, ADR-032): a sign-in without it is treated like an ordinary member.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.rbac import Role
from ihub.reporting.models import Unit
from ihub.reporting.service import ReportingService
from ihub.workspace.service import WorkspaceService
from tests import store_backends
from tests.access_helpers import token_for, user_id
from tests.auth_helpers import Harness, make_harness

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")
PHYS = Unit("unza/nas/physics", "Pure and Applied Physics", "department", "unza/nas")
QUERY = {"dataset": "publications", "metrics": ["count"], "groupby": ["year"]}
PAPER = {
    "title": "Antioxidant activity of Cucurbita moschata",
    "publication_type": "journal_article",
    "year": 2026,
    "doi": "https://doi.org/10.1371/journal.pone.0352400",
}

ALICE = "alice@unza.ac.zm"
BOB = "bob@unza.ac.zm"


@dataclass
class People:
    """One client per person, each signed in with the role and sign-in strength named."""

    alice: TestClient  # analyst, contributor in Chemistry
    bob: TestClient  # analyst, contributor in Physics
    admin_one_step: TestClient
    admin_two_step: TestClient
    executive_one_step: TestClient
    executive_two_step: TestClient
    h: Harness


@pytest.fixture
def people(tmp_path: Path, insights_db: Path) -> People:
    h = make_harness(tmp_path, require_second_factor=True)
    workspace = WorkspaceService(store_backends.workspace_store(tmp_path))
    reporting = ReportingService(
        store_backends.reporting_store(tmp_path), lambda: [SCHOOL, CHEM, PHYS], lambda _: True
    )
    app = create_app(
        lambda: insights_db,
        auth_service=lambda: h.service,
        require_sign_in=True,
        workspace_service=lambda: workspace,
        reporting_service=lambda: reporting,
    )

    def client(address: str, role: Role, *, second_factor: bool = False) -> TestClient:
        c = TestClient(app)
        token = token_for(h, address, role, second_factor=second_factor)
        c.headers["Authorization"] = f"Bearer {token}"
        return c

    found = People(
        alice=client(ALICE, Role.ANALYST),
        bob=client(BOB, Role.ANALYST),
        admin_one_step=client("admin.one@unza.ac.zm", Role.ADMIN),
        admin_two_step=client("admin.two@unza.ac.zm", Role.ADMIN, second_factor=True),
        executive_one_step=client("exec.one@unza.ac.zm", Role.EXECUTIVE),
        executive_two_step=client("exec.two@unza.ac.zm", Role.EXECUTIVE, second_factor=True),
        h=h,
    )
    for address, unit in ((ALICE, CHEM), (BOB, PHYS)):
        assigned = found.admin_two_step.post(
            "/api/reporting/assignments",
            json={"user_id": user_id(h, address), "unit_id": unit.unit_id, "role": "contributor"},
        )
        assert assigned.status_code == 204, assigned.text
    return found


def _refused(response) -> bool:
    return response.status_code in {403, 404}


def test_a_private_dashboard_cannot_be_reached_by_its_id(people: People) -> None:
    board = people.alice.post("/api/dashboards", json={"title": "Mine"}).json()
    url = f"/api/dashboards/{board['dashboard_id']}"
    assert _refused(people.bob.get(url))
    assert _refused(people.bob.patch(url, json={"title": "Taken"}))
    assert _refused(people.bob.delete(url))
    assert _refused(people.bob.put(f"{url}/favourite", json={"favourite": True}))
    assert people.alice.get(url).json()["title"] == "Mine"
    assert board["dashboard_id"] not in {
        d["dashboard_id"] for d in people.bob.get("/api/dashboards").json()
    }


def test_a_chart_is_changed_only_by_its_owner(people: People) -> None:
    body = {"name": "By year", "viz_type": "bar", "params": QUERY}
    chart = people.alice.post("/api/charts", json=body).json()
    url = f"/api/charts/{chart['chart_id']}"
    assert people.bob.patch(url, json={"name": "Mine now"}).status_code == 403
    assert people.bob.delete(url).status_code == 403
    assert people.alice.get(url).json()["name"] == "By year"


def test_an_administrator_needs_the_second_step_to_change_someone_elses_work(
    people: People,
) -> None:
    board = people.alice.post("/api/dashboards", json={"title": "Mine"}).json()
    url = f"/api/dashboards/{board['dashboard_id']}"
    assert _refused(people.admin_one_step.get(url))
    assert _refused(people.admin_one_step.patch(url, json={"title": "Changed"}))
    changed = people.admin_two_step.patch(url, json={"title": "Changed"})
    assert changed.status_code == 200, changed.text


def _submitted_record(people: People) -> str:
    created = people.alice.post(
        "/api/reporting/entries",
        json={
            "year": 2026,
            "quarter": 4,
            "department_id": CHEM.unit_id,
            "kind": "publication",
            "data": PAPER,
        },
    )
    assert created.status_code == 201, created.text
    entry = created.json()
    submitted = people.alice.post(
        f"/api/reporting/entries/{entry['entry_id']}/submit", json={"version": entry["version"]}
    )
    assert submitted.status_code == 200, submitted.text
    return entry["entry_id"]


def test_a_quarterly_record_cannot_be_reached_from_another_department(people: People) -> None:
    entry_id = _submitted_record(people)
    url = f"/api/reporting/entries/{entry_id}"
    assert _refused(people.bob.get(url))
    assert _refused(people.bob.patch(url, json={"version": 2, "data": PAPER}))
    assert _refused(people.bob.delete(url, params={"version": 2}))
    for action, body in (
        ("withdraw", {"version": 2}),
        ("review", {"version": 2, "decision": "approve"}),
        ("contributors", {"user_id": user_id(people.h, BOB)}),
    ):
        assert _refused(people.bob.post(f"{url}/{action}", json=body)), action
    listed = people.bob.get("/api/reporting/entries", params={"year": 2026, "quarter": 4})
    assert entry_id not in {e["entry_id"] for e in listed.json()}


def test_oversight_of_every_record_needs_the_second_step(people: People) -> None:
    entry_id = _submitted_record(people)
    query = {"year": 2026, "quarter": 4}

    def listed(client: TestClient) -> set[str]:
        return {e["entry_id"] for e in client.get("/api/reporting/entries", params=query).json()}

    assert entry_id not in listed(people.executive_one_step)
    assert _refused(people.executive_one_step.get(f"/api/reporting/entries/{entry_id}"))
    assert entry_id in listed(people.executive_two_step)
    assert people.executive_two_step.get(f"/api/reporting/entries/{entry_id}").status_code == 200


def test_you_cannot_sign_out_or_change_someone_elses_account(people: People) -> None:
    alice_sessions = people.alice.get("/api/auth/me/sessions").json()
    session_id = alice_sessions[0]["id"]
    assert people.bob.post(f"/api/auth/me/sessions/{session_id}/revoke").status_code == 404
    assert people.alice.get("/api/auth/me").status_code == 200
    renamed = people.bob.patch(
        "/api/auth/me", json={"name": "Bob B", "user_id": user_id(people.h, ALICE)}
    )
    assert renamed.status_code in {200, 422}
    assert people.alice.get("/api/auth/me").json()["name"] != "Bob B"
