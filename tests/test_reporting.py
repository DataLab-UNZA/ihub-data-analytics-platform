"""Quarterly reporting (ADR-019): validation, scoped access, the workflow and the audit log."""

import io
import re
import shutil
import sqlite3
from dataclasses import dataclass
from datetime import date
from pathlib import Path

import duckdb
import pytest
from docx import Document
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from pptx import Presentation
from pypdf import PdfReader
from pypdf.constants import UserAccessPermissions

from ihub.api.app import create_app
from ihub.auth.errors import (
    ConflictError,
    InvalidRequestError,
    NotFoundError,
    PermissionDeniedError,
    RateLimitedError,
)
from ihub.auth.models import Principal
from ihub.auth.rbac import ROLE_PERMISSIONS, Permission, Role
from ihub.reporting import charts, letterhead, payloads
from ihub.reporting.export_docx import to_docx
from ihub.reporting.export_pdf import to_pdf
from ihub.reporting.export_pptx import to_pptx
from ihub.reporting.export_xlsx import to_xlsx
from ihub.reporting.factory import build_reporting_service, mart_units
from ihub.reporting.limits import RateLimiter
from ihub.reporting.models import (
    Assignment,
    EntryKind,
    EntryStatus,
    Period,
    PeriodStatus,
    ReportingYear,
    Unit,
    UnitRole,
)
from ihub.reporting.report import build_report
from ihub.reporting.service import DuplicateActivityError, ReportingService, ResearchLookups
from ihub.reporting.sqlite_store import SqliteReportingStore
from ihub.reporting.store import EntryQuery, ReportingStore
from ihub.reporting.suggestions import Suggestion, mart_publication_finder, same_person
from ihub.reporting.summary import last_day, summarise
from ihub.settings import Settings
from tests import store_backends
from tests.auth_helpers import ADMIN, STAFF, make_harness
from tests.store_backends import sqlite_only

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")
PHYS = Unit("unza/nas/physics", "Pure and Applied Physics", "department", "unza/nas")
Q4 = Period(2026, 4)
PAPER = {
    "title": "Antioxidant activity of Cucurbita moschata",
    "publication_type": "journal_article",
    "year": 2026,
    "doi": "https://doi.org/10.1371/journal.pone.0352400",
}


def person(name: str, role: Role = Role.MEMBER) -> Principal:
    return Principal(user_id=name, email=f"{name}@unza.ac.zm", role=role)


@dataclass
class World:
    service: ReportingService
    store: ReportingStore
    path: Path
    admin = person("admin", Role.ADMIN)
    author = person("author")
    coauthor = person("coauthor")
    head = person("head", Role.UNIT_HEAD)
    other_head = person("other-head", Role.UNIT_HEAD)
    physicist = person("physicist")
    dean = person("dean")
    executive = person("executive", Role.EXECUTIVE)
    outsider = person("outsider")

    def create(self, who=None, data=None, department=CHEM, kind=EntryKind.PUBLICATION):
        return self.service.create(
            who or self.author,
            period=Q4,
            department_id=department.unit_id,
            kind=kind,
            data=data or PAPER,
        )

    def submitted(self, **kwargs):
        entry = self.create(**kwargs)
        who = kwargs.get("who") or self.author
        return self.service.submit(who, entry.entry_id, version=entry.version)


@pytest.fixture
def world(tmp_path: Path) -> World:
    path = tmp_path / "reporting.sqlite"
    store = store_backends.reporting_store(tmp_path)
    service = ReportingService(store, lambda: [SCHOOL, CHEM, PHYS], lambda _: True)
    w = World(service, store, path)
    for who, unit, role in (
        (w.author, CHEM, UnitRole.CONTRIBUTOR),
        (w.coauthor, CHEM, UnitRole.CONTRIBUTOR),
        (w.head, CHEM, UnitRole.HEAD),
        (w.other_head, PHYS, UnitRole.HEAD),
        (w.physicist, PHYS, UnitRole.CONTRIBUTOR),
        (w.dean, SCHOOL, UnitRole.DEAN),
    ):
        service.assign(w.admin, Assignment(who.user_id, unit.unit_id, role))
    return w


# --- validation --------------------------------------------------


def test_a_publication_is_cleaned_and_its_doi_normalised() -> None:
    parsed = payloads.parse(EntryKind.PUBLICATION, {**PAPER, "title": "  A \x00title\x07 "})
    assert parsed.title == "A title"
    assert parsed.doi == "10.1371/journal.pone.0352400"
    assert payloads.dedupe_key(parsed) == "doi:10.1371/journal.pone.0352400"


@pytest.mark.parametrize(
    ("kind", "data"),
    [
        (EntryKind.PUBLICATION, {**PAPER, "title": "   "}),
        (EntryKind.PUBLICATION, {**PAPER, "doi": "not-a-doi"}),
        (EntryKind.PUBLICATION, {**PAPER, "url": "javascript:alert(1)"}),
        (EntryKind.PUBLICATION, {**PAPER, "publication_type": "poem"}),
        (EntryKind.PUBLICATION, {**PAPER, "department_id": "unza/nas/physics"}),  # unknown field
        (
            EntryKind.CONFERENCE,
            {
                "title": "T",
                "scope": "local",
                "role": "attended",
                "start_date": "2026-11-05",
                "end_date": "2026-11-01",
            },
        ),
        (
            EntryKind.PROJECT,
            {
                "title": "T",
                "funding": "self_generated",
                "status": "ongoing",
                "principal_investigator": "P",
                "total_value": {"currency": "USD", "amount_minor": 100},
                "school_allocation": {"currency": "USD", "amount_minor": 200},  # more than all
            },
        ),
        *[
            (
                EntryKind.GRANT,
                {"title": "T", "funder": "F", "outcome": "awarded", "amount": bad},
            )
            for bad in (
                {"currency": "JPY", "amount_minor": 1},
                {"currency": "ZMW", "amount_minor": 10.5},
                {"currency": "ZMW", "amount_minor": -1},
            )
        ],
        (EntryKind.PLAN, {"description": ""}),
    ],
)
def test_bad_input_is_refused(world: World, kind: EntryKind, data: dict) -> None:
    with pytest.raises(InvalidRequestError):
        world.create(kind=kind, data=data)


GRANT = {
    "title": "Malaria vaccine study",
    "funder": "Research fund",
    "outcome": "awarded",
    "amount": {"currency": "USD", "amount_minor": 2_500_000},
}


def test_money_keeps_its_currency_in_minor_units(world: World) -> None:
    grant = world.create(kind=EntryKind.GRANT, data=GRANT)
    assert grant.data["amount"] == {"currency": "USD", "amount_minor": 2_500_000}
    with pytest.raises(DuplicateActivityError):  # same title and funder
        world.create(who=world.coauthor, kind=EntryKind.GRANT, data=GRANT)
    patent = world.create(
        kind=EntryKind.INNOVATION, data={"title": "A filter", "innovation_type": "patent"}
    )
    assert patent.data["innovation_type"] == "patent"


# --- who may create and see --------------------------------------------------


def test_people_report_only_for_their_own_department(world: World) -> None:
    with pytest.raises(PermissionDeniedError):
        world.create(who=world.author, department=PHYS)
    with pytest.raises(PermissionDeniedError):
        world.create(who=world.outsider)
    with pytest.raises(PermissionDeniedError):
        world.create(who=world.dean)  # a dean reviews; they do not report for a department


def test_a_draft_is_private_to_its_author(world: World) -> None:
    draft = world.create()
    assert world.service.entry(world.author, draft.entry_id) == draft
    for who in (
        world.coauthor,
        world.head,
        world.dean,
        world.executive,
        world.admin,
        world.other_head,
        world.outsider,
    ):
        with pytest.raises(NotFoundError):  # missing, not forbidden: ids cannot be probed
            world.service.entry(who, draft.entry_id)
        assert world.service.entries(who) == []


def test_the_store_query_never_returns_a_colleagues_draft(world: World) -> None:
    draft = world.create()
    chem, school = CHEM.unit_id, SCHOOL.unit_id
    for query in (
        EntryQuery(),
        EntryQuery(mine_of="coauthor"),
        EntryQuery(mine_of="coauthor", departments=[chem]),
        EntryQuery(mine_of="head", departments=[chem]),
        EntryQuery(mine_of="dean", schools=[school]),
        EntryQuery(mine_of="executive", everything=True),
        EntryQuery(mine_of="coauthor", status=EntryStatus.DRAFT, department_id=chem),
        EntryQuery(departments=[chem], schools=[school], everything=True, period=Q4),
    ):
        assert world.store.list_entries(query) == [], query
    assert world.store.list_entries(EntryQuery(mine_of="author")) == [draft]
    listed = world.service.entries(world.coauthor, status=EntryStatus.DRAFT)
    assert listed == []


def test_a_submitted_record_is_visible_to_those_who_review_it_only(world: World) -> None:
    entry = world.submitted()
    for who in (world.author, world.head, world.dean, world.executive, world.admin):
        assert [e.entry_id for e in world.service.entries(who)] == [entry.entry_id], who.user_id
    for who in (world.coauthor, world.other_head, world.physicist, world.outsider):
        assert world.service.entries(who) == [], who.user_id
        with pytest.raises(NotFoundError):
            world.service.entry(who, entry.entry_id)


def test_filters_never_widen_what_a_person_can_see(world: World) -> None:
    world.submitted()
    assert world.service.entries(world.other_head, department_id=CHEM.unit_id) == []
    assert world.service.entries(world.head, mine=True) == []
    assert len(world.service.entries(world.head, period=Q4, status=EntryStatus.SUBMITTED)) == 1
    assert world.service.entries(world.head, period=Period(2026, 3)) == []


# --- changing --------------------------------------------------


def test_only_the_author_changes_a_draft_or_returned_record(world: World) -> None:
    entry = world.submitted()
    with pytest.raises(ConflictError):  # submitted: frozen until reviewed
        world.service.update(world.author, entry.entry_id, version=entry.version, data=PAPER)
    with pytest.raises(PermissionDeniedError):
        world.service.update(world.head, entry.entry_id, version=entry.version, data=PAPER)
    with pytest.raises(NotFoundError):
        world.service.delete(world.other_head, entry.entry_id, version=entry.version)


def test_a_stale_version_is_refused(world: World) -> None:
    draft = world.create()
    world.service.update(world.author, draft.entry_id, version=1, data={**PAPER, "year": 2025})
    with pytest.raises(ConflictError, match="changed since"):
        world.service.update(world.author, draft.entry_id, version=1, data=PAPER)


def test_someone_who_left_the_department_cannot_edit_what_they_entered(world: World) -> None:
    draft = world.create()
    world.service.unassign(
        world.admin, Assignment(world.author.user_id, CHEM.unit_id, UnitRole.CONTRIBUTOR)
    )
    with pytest.raises(PermissionDeniedError):
        world.service.submit(world.author, draft.entry_id, version=draft.version)


def test_a_draft_or_returned_record_can_be_deleted_but_not_a_submitted_one(
    world: World,
) -> None:
    draft = world.create()
    world.service.delete(world.author, draft.entry_id, version=1)
    with pytest.raises(NotFoundError):
        world.service.entry(world.author, draft.entry_id)

    sent = world.submitted(data={**PAPER, "doi": "10.1000/two"})
    with pytest.raises(ConflictError, match="Withdraw"):
        world.service.delete(world.author, sent.entry_id, version=sent.version)
    returned = world.service.review(
        world.head, sent.entry_id, version=sent.version, approve=False, note="Add the DOI."
    )
    world.service.delete(world.author, returned.entry_id, version=returned.version)
    with pytest.raises(NotFoundError):
        world.service.entry(world.author, returned.entry_id)
    assert [e.action for e in world.service.audit(world.admin)][0] == "DELETE"


def test_the_author_can_withdraw_a_submitted_record_until_it_is_reviewed(world: World) -> None:
    sent = world.submitted()
    assert world.service.entry(world.head, sent.entry_id).status is EntryStatus.SUBMITTED
    for who in (world.coauthor, world.head, world.dean, world.admin):
        with pytest.raises((PermissionDeniedError, NotFoundError)):
            world.service.withdraw(who, sent.entry_id, version=sent.version)
    with pytest.raises(ConflictError):  # a stale version
        world.service.withdraw(world.author, sent.entry_id, version=sent.version - 1)

    back = world.service.withdraw(world.author, sent.entry_id, version=sent.version)
    assert back.status is EntryStatus.DRAFT
    assert back.submitted_at is None
    assert back.version == sent.version + 1
    with pytest.raises(NotFoundError):  # a draft is private again
        world.service.entry(world.head, sent.entry_id)
    event = world.service.audit(world.admin)[0]
    assert (event.action, event.actor_id) == ("WITHDRAW", "author")
    assert event.before["status"] == "submitted"
    assert event.after["status"] == "draft"

    again = world.service.submit(world.author, sent.entry_id, version=back.version)
    assert again.status is EntryStatus.SUBMITTED  # and it can go round again


def test_a_reviewed_record_cannot_be_withdrawn(world: World) -> None:
    sent = world.submitted()
    approved = world.service.review(world.head, sent.entry_id, version=sent.version, approve=True)
    with pytest.raises(ConflictError, match="waiting for approval"):
        world.service.withdraw(world.author, sent.entry_id, version=approved.version)
    draft = world.create(data={**PAPER, "doi": "10.1000/draft"})
    with pytest.raises(ConflictError, match="waiting for approval"):
        world.service.withdraw(world.author, draft.entry_id, version=draft.version)


def test_a_review_and_a_withdrawal_at_the_same_moment_have_one_winner(world: World) -> None:
    sent = world.submitted()
    world.service.withdraw(world.author, sent.entry_id, version=sent.version)
    with pytest.raises(NotFoundError):  # the head can no longer even see it
        world.service.review(world.head, sent.entry_id, version=sent.version, approve=True)
    other = world.submitted(data={**PAPER, "doi": "10.1000/race"})
    world.service.review(world.head, other.entry_id, version=other.version, approve=True)
    with pytest.raises(ConflictError):  # the review won
        world.service.withdraw(world.author, other.entry_id, version=other.version)


def test_a_locked_quarter_blocks_withdrawing_and_deleting(world: World) -> None:
    sent = world.submitted()
    draft = world.create(data={**PAPER, "doi": "10.1000/locked"})
    world.service.set_period_status(world.dean, Q4, SCHOOL.unit_id, PeriodStatus.LOCKED)
    with pytest.raises(ConflictError, match="locked"):
        world.service.withdraw(world.author, sent.entry_id, version=sent.version)
    with pytest.raises(ConflictError, match="locked"):
        world.service.delete(world.author, draft.entry_id, version=draft.version)


# --- review --------------------------------------------------


def test_return_with_a_note_then_resubmit_and_approve(world: World) -> None:
    entry = world.submitted()
    with pytest.raises(InvalidRequestError, match="what needs to change"):
        world.service.review(world.head, entry.entry_id, version=entry.version, approve=False)
    back = world.service.review(
        world.head, entry.entry_id, version=entry.version, approve=False, note="Add the DOI"
    )
    assert back.status is EntryStatus.RETURNED
    assert back.review_note == "Add the DOI"
    fixed = world.service.update(world.author, back.entry_id, version=back.version, data=PAPER)
    again = world.service.submit(world.author, fixed.entry_id, version=fixed.version)
    assert again.review_note is None
    done = world.service.review(world.dean, again.entry_id, version=again.version, approve=True)
    assert done.status is EntryStatus.APPROVED
    assert done.reviewed_by == "dean"


def test_who_may_review(world: World) -> None:
    entry = world.submitted()
    with pytest.raises(PermissionDeniedError):  # sees everything, reviews nothing
        world.service.review(world.executive, entry.entry_id, version=2, approve=True)
    with pytest.raises(NotFoundError):
        world.service.review(world.other_head, entry.entry_id, version=2, approve=True)
    with pytest.raises(PermissionDeniedError):
        world.service.review(world.author, entry.entry_id, version=2, approve=True)


def test_nobody_reviews_their_own_record(world: World) -> None:
    own = world.submitted(who=world.head)
    with pytest.raises(PermissionDeniedError, match="Someone else"):
        world.service.review(world.head, own.entry_id, version=own.version, approve=True)
    approved = world.service.review(world.dean, own.entry_id, version=own.version, approve=True)
    assert approved.status is EntryStatus.APPROVED


# --- duplicates --------------------------------------------------


def test_a_colleague_cannot_enter_the_same_paper_twice_but_can_join_it(world: World) -> None:
    first = world.create()
    retyped = {
        **PAPER,
        "title": "ANTIOXIDANT activity - of cucurbita moschata.",
        "doi": "10.1371/JOURNAL.PONE.0352400",
    }
    with pytest.raises(DuplicateActivityError) as caught:
        world.create(who=world.coauthor, data=retyped)
    assert caught.value.existing_id == first.entry_id
    joined = world.service.join(world.coauthor, first.entry_id)
    assert joined.contributors == {"coauthor"}
    assert [e.entry_id for e in world.service.entries(world.coauthor)] == [first.entry_id]
    with pytest.raises(PermissionDeniedError):  # joining does not give editing rights
        world.service.update(world.coauthor, first.entry_id, version=1, data=PAPER)


def test_titles_identify_a_paper_without_a_doi(world: World) -> None:
    untagged = {key: value for key, value in PAPER.items() if key != "doi"}
    world.create(data=untagged)
    with pytest.raises(DuplicateActivityError):
        world.create(who=world.coauthor, data={**untagged, "title": PAPER["title"].upper() + "!"})


def test_the_same_paper_in_another_department_or_quarter_is_not_blocked(world: World) -> None:
    world.create()
    world.create(who=world.physicist, department=PHYS)  # and nothing about Chemistry leaks
    world.service.create(
        world.author,
        period=Period(2027, 1),
        department_id=CHEM.unit_id,
        kind=EntryKind.PUBLICATION,
        data=PAPER,
    )


def test_joining_is_limited_to_the_department(world: World) -> None:
    first = world.create()
    for who in (world.physicist, world.outsider, world.dean):
        with pytest.raises(NotFoundError):
            world.service.join(who, first.entry_id)


def test_editing_into_a_duplicate_is_refused(world: World) -> None:
    world.create()
    other = world.create(data={**PAPER, "doi": "10.1000/other", "title": "Another"})
    with pytest.raises(DuplicateActivityError):
        world.service.update(world.author, other.entry_id, version=1, data=PAPER)


@sqlite_only
def test_the_database_itself_refuses_a_duplicate(world: World) -> None:
    """Even if two requests pass the check together, the unique index stops the second."""
    first = world.create()
    with sqlite3.connect(world.path) as con, pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO entries SELECT 'copy', year, quarter, school_id, department_id, kind, "
            "status, author_id, data, dedupe_key, version, created_at, updated_at, "
            "submitted_at, reviewed_at, reviewed_by, review_note FROM entries "
            "WHERE entry_id = ?",
            (first.entry_id,),
        )


# --- locking --------------------------------------------------


def test_a_locked_quarter_cannot_change(world: World) -> None:
    draft = world.create()
    waiting = world.submitted(who=world.coauthor, data={**PAPER, "doi": "10.1000/two"})
    for who in (world.head, world.executive, world.author):
        with pytest.raises(PermissionDeniedError):
            world.service.set_period_status(who, Q4, SCHOOL.unit_id, PeriodStatus.LOCKED)
    world.service.set_period_status(world.dean, Q4, SCHOOL.unit_id, PeriodStatus.LOCKED)
    for change in (
        lambda: world.create(data={**PAPER, "doi": "10.1000/three"}),
        lambda: world.service.submit(world.author, draft.entry_id, version=1),
        lambda: world.service.update(world.author, draft.entry_id, version=1, data=PAPER),
        lambda: world.service.delete(world.author, draft.entry_id, version=1),
        lambda: world.service.review(world.head, waiting.entry_id, version=2, approve=True),
        lambda: world.service.join(world.coauthor, draft.entry_id),
    ):
        with pytest.raises(ConflictError, match="locked"):
            change()
    world.service.set_period_status(world.admin, Q4, SCHOOL.unit_id, PeriodStatus.OPEN)
    world.service.submit(world.author, draft.entry_id, version=1)


# --- administration and audit --------------------------------------------------


def test_only_an_administrator_assigns_roles_to_the_right_kind_of_unit(world: World) -> None:
    wanted = Assignment("someone", CHEM.unit_id, UnitRole.CONTRIBUTOR)
    for who in (world.head, world.dean, world.executive):
        with pytest.raises(PermissionDeniedError):
            world.service.assign(who, wanted)
    with pytest.raises(InvalidRequestError):
        world.service.assign(world.admin, Assignment("x", SCHOOL.unit_id, UnitRole.HEAD))
    with pytest.raises(InvalidRequestError):
        world.service.assign(world.admin, Assignment("x", CHEM.unit_id, UnitRole.DEAN))
    with pytest.raises(InvalidRequestError):
        world.service.assign(world.admin, Assignment("x", "unza/law", UnitRole.CONTRIBUTOR))


def test_an_unknown_user_cannot_be_assigned(tmp_path: Path) -> None:
    store = SqliteReportingStore(tmp_path / "r.sqlite")
    service = ReportingService(store, lambda: [SCHOOL, CHEM], lambda _: False)
    with pytest.raises(NotFoundError):
        service.assign(
            person("admin", Role.ADMIN), Assignment("ghost", CHEM.unit_id, UnitRole.HEAD)
        )


def test_every_change_is_audited_with_before_and_after(world: World) -> None:
    entry = world.submitted()
    world.service.review(world.head, entry.entry_id, version=2, approve=True)
    events = world.service.audit(world.admin, entry.entry_id)
    assert [e.action for e in events] == ["APPROVE", "SUBMIT", "CREATE"]
    approve = events[0]
    assert (approve.actor_id, approve.before["status"], approve.after["status"]) == (
        "head",
        "submitted",
        "approved",
    )
    with pytest.raises(PermissionDeniedError):
        world.service.audit(world.head)


@sqlite_only
def test_the_audit_log_cannot_be_rewritten(world: World) -> None:
    world.create()
    for statement in ("UPDATE audit_log SET actor_id = 'x'", "DELETE FROM audit_log"):
        with sqlite3.connect(world.path) as con, pytest.raises(sqlite3.DatabaseError):
            con.execute(statement)


def test_a_refused_change_leaves_no_audit_record(world: World) -> None:
    draft = world.create()
    before = len(world.service.audit(world.admin))
    with pytest.raises(ConflictError):
        world.service.update(world.author, draft.entry_id, version=9, data=PAPER)
    assert len(world.service.audit(world.admin)) == before


@sqlite_only
def test_records_survive_reopening_the_store(world: World) -> None:
    entry = world.submitted()
    reopened = SqliteReportingStore(world.path)
    assert reopened.get_entry(entry.entry_id) == entry


def test_the_new_permissions_go_to_the_right_roles() -> None:
    holders = lambda p: {role for role, granted in ROLE_PERMISSIONS.items() if p in granted}  # noqa: E731
    assert holders(Permission.REPORTING_MANAGE) == {Role.ADMIN}
    assert holders(Permission.REPORTING_OVERVIEW) == {Role.ADMIN, Role.EXECUTIVE}


# --- units and switching on --------------------------------------------------


@pytest.fixture
def units_db(insights_db: Path, tmp_path: Path) -> Path:
    copy = tmp_path / "units.duckdb"
    shutil.copy(insights_db, copy)
    with duckdb.connect(str(copy)) as con:
        con.execute(
            "INSERT INTO marts.dim_org VALUES ('s1','unza/med','School of Medicine','unza_unit',"
            "'school',NULL,'School of Medicine','ZM',NULL)"
        )
    return copy


def test_units_come_from_the_research_mart(units_db: Path) -> None:
    units = mart_units(lambda: units_db, "School of Medicine")()
    assert [(u.kind, u.name) for u in units] == [
        ("school", "School of Medicine"),
        ("department", "Department of Public Health"),
    ]
    assert {u.school_id for u in units} == {"unza/med"}
    assert mart_units(lambda: units_db, "School of Nothing")() == []


def test_reporting_is_off_unless_switched_on(insights_db: Path, tmp_path: Path) -> None:
    off = Settings(_env_file=None)
    assert off.ihub_reporting_enabled is False
    assert build_reporting_service(off, lambda: insights_db, lambda: None) is None
    on = Settings(
        _env_file=None, ihub_reporting_enabled=True, ihub_reporting_db_path=tmp_path / "x.sqlite"
    )
    assert build_reporting_service(on, lambda: insights_db, lambda: None) is not None


# --- the API -------------------------------------------------------------------------------------


@pytest.fixture
def api(insights_db: Path, tmp_path: Path):
    h = make_harness(tmp_path)
    admin_token = h.sign_in_by_email(ADMIN).access_token
    staff_token = h.sign_in_by_email(STAFF).access_token
    service = ReportingService(
        SqliteReportingStore(tmp_path / "api.sqlite"), lambda: [SCHOOL, CHEM, PHYS], lambda _: True
    )
    app = create_app(
        lambda: insights_db,
        auth_service=lambda: h.service,
        require_sign_in=True,
        reporting_service=lambda: service,
    )

    def client(token: str | None = None) -> TestClient:
        c = TestClient(app)
        if token:
            c.headers["Authorization"] = f"Bearer {token}"
        return c

    staff_id = h.service.principal(staff_token).user_id
    return client(), client(admin_token), client(staff_token), staff_id


def test_the_api_needs_a_signed_in_user(api) -> None:
    anonymous, *_ = api
    for method, path in (
        ("get", "/api/reporting/me"),
        ("get", "/api/reporting/entries"),
        ("post", "/api/reporting/entries"),
        ("get", "/api/reporting/audit"),
    ):
        assert getattr(anonymous, method)(path).status_code == 401, path


def test_sign_in_is_required_even_where_research_pages_are_open(insights_db: Path) -> None:
    open_app = TestClient(create_app(lambda: insights_db, require_sign_in=False))
    assert open_app.get("/api/reporting/entries").status_code in (401, 503)


def test_a_switched_off_deployment_says_so(insights_db: Path, tmp_path: Path) -> None:
    h = make_harness(tmp_path)
    client = TestClient(
        create_app(
            lambda: insights_db,
            auth_service=lambda: h.service,
            require_sign_in=True,
            reporting_service=lambda: None,
        )
    )
    client.headers["Authorization"] = f"Bearer {h.sign_in_by_email(ADMIN).access_token}"
    response = client.get("/api/reporting/me")
    assert response.status_code == 503
    assert "not switched on" in response.json()["detail"]


def test_the_workflow_over_the_api(api) -> None:
    _, admin, staff, staff_id = api
    body = {
        "year": 2026,
        "quarter": 4,
        "department_id": CHEM.unit_id,
        "kind": "publication",
        "data": PAPER,
    }
    assert staff.post("/api/reporting/entries", json=body).status_code == 403  # no assignment
    grant = {"user_id": staff_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    assert staff.post("/api/reporting/assignments", json=grant).status_code == 403
    assert admin.post("/api/reporting/assignments", json=grant).status_code == 204
    me = staff.get("/api/reporting/me").json()
    assert me["assignments"] == [{"unit_id": CHEM.unit_id, "role": "contributor"}]

    created = staff.post("/api/reporting/entries", json=body)
    assert created.status_code == 201
    entry = created.json()
    assert entry["mine"] is True
    assert "author_id" not in entry
    again = staff.post("/api/reporting/entries", json=body)
    assert again.status_code == 409
    assert again.json()["existing_entry_id"] == entry["entry_id"]

    path = f"/api/reporting/entries/{entry['entry_id']}"
    assert admin.get(path).status_code == 404  # still a private draft
    sent = staff.post(f"{path}/submit", json={"version": 1})
    assert sent.json()["status"] == "submitted"
    assert admin.get(path).status_code == 200
    assert staff.delete(path, params={"version": 2}).status_code == 409  # withdraw it first
    assert admin.post(f"{path}/withdraw", json={"version": 2}).status_code in (403, 404)
    back = staff.post(f"{path}/withdraw", json={"version": 2})
    assert back.status_code == 200
    assert back.json()["status"] == "draft"
    assert admin.get(path).status_code == 404  # private again
    assert staff.post(f"{path}/withdraw", json={"version": 3}).status_code == 409
    assert staff.delete(path, params={"version": 3}).status_code == 204
    assert staff.get(path).status_code == 404


def test_the_api_refuses_identity_and_unknown_fields_in_a_request(api) -> None:
    _, admin, staff, staff_id = api
    admin.post(
        "/api/reporting/assignments",
        json={"user_id": staff_id, "unit_id": CHEM.unit_id, "role": "contributor"},
    )
    body = {
        "year": 2026,
        "quarter": 4,
        "department_id": CHEM.unit_id,
        "kind": "publication",
        "data": PAPER,
        "author_id": "someone-else",
    }
    assert staff.post("/api/reporting/entries", json=body).status_code == 422
    body.pop("author_id")
    body["quarter"] = 5
    assert staff.post("/api/reporting/entries", json=body).status_code == 422
    assert staff.get("/api/reporting/entries", params={"year": 2026}).status_code == 400


# --- suggestions and limits ----------------------------------------------------------------------


@pytest.mark.parametrize(
    ("name", "author", "expected"),
    [
        ("Alice Mwansa", "Mwansa, Alice", True),
        ("Dr. Alice Mwansa", "Alice B. Mwansa", True),
        ("Alice Mwansa", "Alice Banda", False),
        ("Mwansa", "Alice Mwansa", False),  # one word is not enough to say who someone is
        ("Alice Chanda Mwansa", "Alice Mwansa", True),
    ],
)
def test_names_are_matched_cautiously(name: str, author: str, expected: bool) -> None:
    assert same_person(name, author) is expected


def test_suggestions_come_from_the_research_data(insights_db: Path) -> None:
    find = mart_publication_finder(lambda: insights_db)
    by_name = find("Alice Mwansa", 2020, "")
    assert by_name
    assert all(item.year == 2020 for item in by_name)
    assert find("Nobody At All", 2020, "") == []
    assert find(None, 2020, "") == []
    searched = find(None, 2020, by_name[0].title)
    assert by_name[0].title in [item.title for item in searched]
    assert find("Alice Mwansa", 2020, "ab") == []  # too short to search
    assert find(None, 2020, "100% _ not a pattern") == []


def test_suggestions_mark_what_the_department_already_reported(tmp_path: Path) -> None:
    found = Suggestion(
        PAPER["title"], "journal_article", 2026, "10.1371/journal.pone.0352400", None
    )
    broken = Suggestion("Another paper", "other", 2026, "not-a-doi", None)
    service = ReportingService(
        SqliteReportingStore(tmp_path / "s.sqlite"),
        lambda: [SCHOOL, CHEM, PHYS],
        lambda _: True,
        research=ResearchLookups(find_publications=lambda name, year, search: [found, broken]),
    )
    service.assign(
        person("admin", Role.ADMIN), Assignment("author", CHEM.unit_id, UnitRole.CONTRIBUTOR)
    )
    author = person("author")
    entry = service.create(
        author, period=Q4, department_id=CHEM.unit_id, kind=EntryKind.PUBLICATION, data=PAPER
    )
    results = service.suggestions(author, period=Q4, department_id=CHEM.unit_id)
    assert [existing for _, existing in results] == [entry.entry_id, None]
    assert results[1][0].doi is None  # a malformed source DOI is not offered
    with pytest.raises(PermissionDeniedError):
        service.suggestions(author, period=Q4, department_id=PHYS.unit_id)


def test_a_person_changing_things_too_fast_is_asked_to_wait() -> None:
    now = [0.0]
    limiter = RateLimiter(limit=2, window=60, clock=lambda: now[0])
    limiter.check("a")
    limiter.check("a")
    with pytest.raises(RateLimitedError) as refused:
        limiter.check("a")
    assert refused.value.retry_after == 61
    limiter.check("b")  # one person's limit is not another's
    now[0] = 60
    limiter.check("a")


def test_the_limit_follows_the_signed_in_person_not_the_request(api) -> None:
    _, admin, staff, staff_id = api
    body = {"user_id": staff_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    for _ in range(60):
        admin.post("/api/reporting/assignments", json=body)
    assert admin.post("/api/reporting/assignments", json=body).status_code == 429
    # Another person's token has its own allowance, whatever the request says about identity.
    other = staff.post("/api/reporting/assignments", json=body, headers={"X-User-Id": "admin"})
    assert other.status_code == 403  # judged as themselves: not an administrator, not limited


def test_the_api_limits_changes_but_not_reading(api) -> None:
    _, admin, _, staff_id = api
    body = {"user_id": staff_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    codes = [admin.post("/api/reporting/assignments", json=body).status_code for _ in range(61)]
    assert codes[:60] == [204] * 60
    assert codes[60] == 429
    assert admin.get("/api/reporting/me").status_code == 200


# --- staffing (ADR-020) --------------------------------------------------------------------------

STAFFING = {name: 1 for name in payloads.Staffing.model_fields}


@pytest.mark.parametrize(
    "change",
    [
        {"phd_students": -1},
        {"phd_students": 10_001},
        {"phd_students": 1.5},
        {"phd_students": "3"},
        {"staff_names": "A. Person"},  # numbers only: no field for people
    ],
)
def test_staffing_accepts_only_whole_numbers(world: World, change: dict) -> None:
    with pytest.raises(InvalidRequestError):
        world.create(who=world.head, kind=EntryKind.STAFFING, data={**STAFFING, **change})


def test_every_staffing_number_is_required(world: World) -> None:
    missing = {k: v for k, v in STAFFING.items() if k != "postdocs"}
    with pytest.raises(InvalidRequestError):
        world.create(who=world.head, kind=EntryKind.STAFFING, data=missing)


def test_only_a_head_reports_staffing(world: World) -> None:
    for who in (world.author, world.dean, world.admin, world.other_head):
        with pytest.raises(PermissionDeniedError):
            world.create(who=who, kind=EntryKind.STAFFING, data=STAFFING)
    entry = world.create(who=world.head, kind=EntryKind.STAFFING, data=STAFFING)
    with pytest.raises(NotFoundError):  # nobody can link themselves to it and read it
        world.service.join(world.author, entry.entry_id)
    sent = world.service.submit(world.head, entry.entry_id, version=1)
    with pytest.raises(NotFoundError):
        world.service.entry(world.author, sent.entry_id)
    with pytest.raises(PermissionDeniedError):  # not their own
        world.service.review(world.head, sent.entry_id, version=2, approve=True)
    done = world.service.review(world.dean, sent.entry_id, version=2, approve=True)
    assert done.status is EntryStatus.APPROVED


def test_one_staffing_return_per_quarter(world: World) -> None:
    world.create(who=world.head, kind=EntryKind.STAFFING, data=STAFFING)
    with pytest.raises(DuplicateActivityError, match="already has a staffing return"):
        world.create(who=world.head, kind=EntryKind.STAFFING, data={**STAFFING, "postdocs": 9})


def _approve(world: World, entry, author, reviewer):
    sent = world.service.submit(author, entry.entry_id, version=entry.version)
    return world.service.review(reviewer, entry.entry_id, version=sent.version, approve=True)


def test_last_quarters_approved_staffing_can_be_copied(world: World) -> None:
    q1 = Period(2027, 1)  # the quarter before it is in the previous year
    copy = lambda who: world.service.copy_previous(  # noqa: E731
        who, period=q1, department_id=CHEM.unit_id, kind=EntryKind.STAFFING
    )
    world.create(who=world.head, kind=EntryKind.STAFFING, data=STAFFING)  # never approved
    assert copy(world.head) == []
    world.service.delete(
        world.head, world.service.entries(world.head, mine=True)[0].entry_id, version=1
    )
    approved = world.create(
        who=world.head, kind=EntryKind.STAFFING, data={**STAFFING, "postdocs": 4}
    )
    _approve(world, approved, world.head, world.dean)
    copies = copy(world.head)
    assert [(c.data["postdocs"], c.status, c.period) for c in copies] == [
        (4, EntryStatus.DRAFT, q1)
    ]
    assert copy(world.head) == []  # nothing twice
    for who in (world.author, world.outsider, world.physicist, world.dean):
        with pytest.raises(PermissionDeniedError):
            copy(who)


def test_copying_keeps_to_the_rules(world: World) -> None:
    with pytest.raises(InvalidRequestError):
        world.service.copy_previous(
            world.author, period=Q4, department_id=CHEM.unit_id, kind=EntryKind.PUBLICATION
        )
    with pytest.raises(PermissionDeniedError):
        world.service.copy_previous(
            world.author, period=Q4, department_id=CHEM.unit_id, kind=EntryKind.STAFFING
        )
    assert Period(2020, 1).previous() is None
    assert Period(2027, 1).previous() == Period(2026, 4)
    world.service.set_period_status(
        world.dean, Period(2027, 1), SCHOOL.unit_id, PeriodStatus.LOCKED
    )
    entry = world.create(who=world.head, kind=EntryKind.STAFFING, data=STAFFING)
    _approve(world, entry, world.head, world.dean)
    with pytest.raises(ConflictError):
        world.service.copy_previous(
            world.head,
            period=Period(2027, 1),
            department_id=CHEM.unit_id,
            kind=EntryKind.STAFFING,
        )


def test_copying_over_the_api(api) -> None:
    _, admin, staff, staff_id = api
    admin.post(
        "/api/reporting/assignments",
        json={"user_id": staff_id, "unit_id": CHEM.unit_id, "role": "contributor"},
    )
    body = {"year": 2026, "quarter": 4, "department_id": CHEM.unit_id, "kind": "staffing"}
    assert staff.post("/api/reporting/copy-previous", json=body).status_code == 403
    assert admin.post("/api/reporting/copy-previous", json=body).status_code == 403  # not a head
    equipment = {**body, "kind": "equipment"}  # no longer collected (ADR-021)
    assert staff.post("/api/reporting/copy-previous", json=equipment).status_code == 422


# --- the quarter's figures (ADR-020) -------------------------------------------------------------


def _record(world: World, kind, data, *, period=Q4, department=CHEM, approve=True):
    who, head = (world.author, world.head)
    if department is PHYS:
        who, head = world.physicist, world.other_head
    if kind is EntryKind.STAFFING:
        who, head = head, world.dean
    entry = world.service.create(
        who, period=period, department_id=department.unit_id, kind=kind, data=data
    )
    sent = world.service.submit(who, entry.entry_id, version=entry.version)
    if approve:
        world.service.review(head, sent.entry_id, version=sent.version, approve=True)
    return sent


PROJECT = {
    "title": "Late study",
    "funding": "self_generated",
    "status": "ongoing",
    "principal_investigator": "P",
    "end_date": "2026-06-30",
}


def test_only_approved_records_are_counted_and_compared(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, PAPER)
    _record(world, EntryKind.PUBLICATION, {**PAPER, "doi": "10.1000/old"}, period=Period(2026, 3))
    _record(world, EntryKind.COLLABORATION, {"partner": "Waiting partner"}, approve=False)
    world.create(kind=EntryKind.OUTREACH, data={"title": "A draft"})
    figures = summarise(world.service.quarter(world.dean, Q4))
    activity = {row["kind"]: (row["current"], row["previous"]) for row in figures["activity"]}
    assert activity["publication"] == (1, 1)
    assert activity["collaboration"] == (0, 0)
    assert activity["outreach"] == (0, 0)
    assert figures["waiting"] == 1


def test_a_shared_activity_counts_once_for_the_school(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, PAPER)
    _record(world, EntryKind.PUBLICATION, PAPER, department=PHYS)
    figures = summarise(world.service.quarter(world.dean, Q4))
    assert figures["activity"][0]["current"] == 1
    assert [d["counts"]["publication"] for d in figures["departments"]] == [1, 1]


def test_staffing_is_added_up_and_missing_is_not_zero(world: World) -> None:
    empty = summarise(world.service.quarter(world.dean, Q4))
    assert empty["staffing"] is None
    assert empty["departments"][0]["staffing"] is None
    assert empty["attention"]["no_staffing"] == [CHEM.name, PHYS.name]
    numbers = {**STAFFING, "phd_students": 3, "masters_students": 13}
    _record(world, EntryKind.STAFFING, numbers)
    figures = summarise(world.service.quarter(world.dean, Q4))
    assert figures["staffing"]["academic"] == 8
    assert figures["staffing"]["female"] == 4
    assert figures["staffing"]["students_per_academic"] == 2.0
    assert figures["staffing"]["departments_reporting"] == 1
    assert figures["attention"]["no_staffing"] == [PHYS.name]
    nobody = {name: 0 for name in STAFFING}
    _record(world, EntryKind.STAFFING, nobody, department=PHYS)
    physics = summarise(world.service.quarter(world.other_head, Q4))
    assert physics["staffing"]["students_per_academic"] is None  # no division by zero


def test_overdue_projects_need_attention(world: World) -> None:
    _record(world, EntryKind.PROJECT, PROJECT)
    _record(world, EntryKind.PROJECT, {**PROJECT, "title": "On time", "end_date": "2026-12-31"})
    figures = summarise(world.service.quarter(world.head, Q4))
    assert [p["title"] for p in figures["attention"]["overdue_projects"]] == ["Late study"]
    assert 'Past its end date but still "ongoing": Late study' in figures["follow_up"][0]
    assert last_day(Period(2026, 1)).isoformat() == "2026-03-31"
    assert last_day(Q4).isoformat() == "2026-12-31"


def test_each_person_sees_only_their_departments_figures(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, PAPER)
    names = lambda who: [u.name for u in world.service.quarter(who, Q4).departments]  # noqa: E731
    assert names(world.dean) == names(world.executive) == [CHEM.name, PHYS.name]
    assert names(world.head) == [CHEM.name]
    assert summarise(world.service.quarter(world.other_head, Q4))["activity"][0]["current"] == 0
    for who, department in (
        (world.author, None),
        (world.outsider, None),
        (world.head, PHYS.unit_id),
        (world.dean, "unza/nas/unknown"),
    ):
        with pytest.raises(PermissionDeniedError):
            world.service.quarter(who, Q4, department)


def test_the_figures_over_the_api(api) -> None:
    _, admin, staff, _ = api
    assert admin.get("/api/reporting/me").json()["can_view_figures"] is True
    assert staff.get("/api/reporting/me").json()["can_view_figures"] is False
    query = {"year": 2026, "quarter": 4}
    assert staff.get("/api/reporting/summary", params=query).status_code == 403
    body = admin.get("/api/reporting/summary", params=query).json()
    assert body["previous"] == {"year": 2026, "quarter": 3}
    assert body["staffing"] is None


# --- report export (ADR-020) ---------------------------------------------------------------------


def _word_text(content: bytes) -> str:
    document = Document(io.BytesIO(content))
    cells = [c.text for t in document.tables for row in t.rows for c in row.cells]
    return "\n".join([p.text for p in document.paragraphs] + cells)


def _slide_text(content: bytes) -> str:
    found = []
    for slide in Presentation(io.BytesIO(content)).slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                found.append(shape.text_frame.text)
            if shape.has_table:
                found += [c.text for row in shape.table.rows for c in row.cells]
    return "\n".join(found)


def test_the_word_report_has_every_part_and_only_approved_records(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, PAPER)
    _record(world, EntryKind.STAFFING, STAFFING)
    _record(world, EntryKind.PROJECT, PROJECT)
    _record(world, EntryKind.COLLABORATION, {"partner": "Waiting partner"}, approve=False)
    world.create(kind=EntryKind.OUTREACH, data={"title": "Private draft"})
    text = _word_text(world.service.export(world.dean, Q4, "docx"))
    for part in "ABCEFGHIJ":
        assert f"Part {part}:" in text
    assert "Part D:" not in text
    assert "Part D of the university's form" in text
    for expected in (PAPER["title"], "Late study", "All departments of the school"):
        assert expected in text
    assert "1 submitted record(s) still waiting" in text
    assert "Waiting partner" not in text
    assert "Private draft" not in text
    assert "Not reported" in text
    assert "NONE" in text
    assert "Designs and trade marks are not collected" in text
    assert "Ends 2026-06-30" in text  # a project with only an end date


def test_the_slides_hold_the_same_figures(world: World) -> None:
    _record(world, EntryKind.STAFFING, STAFFING)
    for number in range(25):
        _record(world, EntryKind.PLAN, {"description": f"Plan number {number}. " + "long " * 80})
    content = world.service.export(world.dean, Q4, "pptx")
    text = _slide_text(content)
    assert "Staff and postgraduate students" in text
    assert CHEM.name in text
    assert "Not reported" in text  # a department with no staffing return is not shown as zero
    assert all(f"Plan number {number}." in text for number in range(25))  # nothing cut off
    assert "Way forward (continued)" in text


def test_a_heads_report_covers_only_their_department_and_says_so(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, {**PAPER, "title": "Chemistry only"})
    _record(
        world,
        EntryKind.PUBLICATION,
        {**PAPER, "title": "Physics only", "doi": "10.1000/p"},
        department=PHYS,
    )
    text = _word_text(world.service.export(world.head, Q4, "docx"))
    assert f"{CHEM.name} only" in text
    assert "Chemistry only" in text
    assert "Physics only" not in text
    for who, department in ((world.author, None), (world.head, PHYS.unit_id)):
        with pytest.raises(PermissionDeniedError):
            world.service.export(who, Q4, "docx", department)
    with pytest.raises(InvalidRequestError):
        world.service.export(world.dean, Q4, "exe")


def test_typed_text_cannot_break_or_script_a_document(world: World) -> None:
    hostile = '=HYPERLINK("http://evil.example") <w:p/> & </a:t> \ud800'.replace("\ud800", "x")
    _record(world, EntryKind.PROJECT, {**PROJECT, "title": hostile + "\x07\x00"})
    for file_format, read in (("docx", _word_text), ("pptx", _slide_text)):
        content = world.service.export(world.dean, Q4, file_format)
        if file_format == "docx":
            assert hostile in read(content)  # kept exactly, as plain text


def test_every_export_is_audited(world: World) -> None:
    world.service.export(world.head, Q4, "docx")
    event = world.service.audit(world.admin)[0]
    assert (event.action, event.actor_id) == ("EXPORT_REPORT", "head")
    assert event.after == {"format": "docx", "departments": [CHEM.unit_id]}


def test_exports_over_the_api(api) -> None:
    anonymous, admin, staff, _ = api
    query = {"year": 2026, "quarter": 4, "format": "docx"}
    assert anonymous.get("/api/reporting/export", params=query).status_code == 401
    assert staff.get("/api/reporting/export", params=query).status_code == 403
    bad = admin.get("/api/reporting/export", params={**query, "format": "exe"})
    assert bad.status_code in (400, 422)
    response = admin.get("/api/reporting/export", params=query)
    assert response.status_code == 200
    assert response.content[:2] == b"PK"
    assert response.headers["content-disposition"] == (
        'attachment; filename="research-report-2026-Q4.docx"'
    )
    codes = [admin.get("/api/reporting/export", params=query).status_code for _ in range(10)]
    assert codes[-1] == 429


# --- grants, patents and funding (ADR-019) -------------------------------------------------------


def _fund(world: World) -> None:
    _record(world, EntryKind.GRANT, GRANT)
    kwacha = {"currency": "ZMW", "amount_minor": 5_000_050}
    _record(world, EntryKind.GRANT, {**GRANT, "title": "Second", "amount": kwacha})
    _record(world, EntryKind.GRANT, {**GRANT, "title": "Waiting", "outcome": "submitted"})
    _record(world, EntryKind.GRANT, GRANT, department=PHYS)  # the same grant, shared
    _record(
        world,
        EntryKind.PROJECT,
        {**PROJECT, "total_value": kwacha, "school_allocation": kwacha, "funder": "Council"},
    )
    _record(world, EntryKind.INNOVATION, {"title": "A filter", "innovation_type": "patent"})


def test_funding_is_added_up_by_currency_and_never_converted(world: World) -> None:
    _fund(world)
    figures = summarise(world.service.quarter(world.dean, Q4))["funding"]
    assert figures["grants"] == {"submitted": 1, "awarded": 2, "not_awarded": 0}
    assert figures["awarded"] == [
        {"currency": "USD", "amount_minor": 2_500_000},  # once, though two departments
        {"currency": "ZMW", "amount_minor": 5_000_050},
    ]
    assert figures["project_value"] == [{"currency": "ZMW", "amount_minor": 5_000_050}]
    assert figures["patents"] == 1


def test_the_reports_show_grants_patents_and_amounts(world: World) -> None:
    _fund(world)
    word = _word_text(world.service.export(world.dean, Q4, "docx"))
    for expected in (
        "Grant applications",
        "Malaria vaccine study",
        "ZMW 50,000.50",
        "USD 25,000.00",
        "Council",
        "Patent: A filter",
    ):
        assert expected in word, expected
    slides = _slide_text(world.service.export(world.dean, Q4, "pptx"))
    assert "Research projects and funding" in slides
    assert "USD 25,000.00; ZMW 50,000.50" in slides


# --- four formats from one report, and the charts (ADR-021) --------------------------------------


def _pdf_text(content: bytes) -> str:
    reader = PdfReader(io.BytesIO(content))
    if reader.is_encrypted:
        reader.decrypt("")
    return "\n".join(page.extract_text() for page in reader.pages)


def _xlsx_text(content: bytes) -> str:
    book = load_workbook(io.BytesIO(content))
    return "\n".join(
        str(cell.value)
        for sheet in book.worksheets
        for row in sheet.iter_rows()
        for cell in row
        if cell.value is not None
    )


WRITERS = {"docx": to_docx, "pdf": to_pdf, "xlsx": to_xlsx, "pptx": to_pptx}
READERS = {"docx": _word_text, "pdf": _pdf_text, "xlsx": _xlsx_text, "pptx": _slide_text}


def _squeezed(text: str) -> str:
    """Text without spaces or line breaks, as a PDF or a narrow table cell may wrap it."""
    return "".join(text.split())


def _full_quarter(world: World) -> None:
    _fund(world)
    _record(world, EntryKind.STAFFING, {**STAFFING, "professors_female": 3})
    _record(world, EntryKind.PUBLICATION, PAPER)
    _record(
        world,
        EntryKind.PUBLICATION,
        {**PAPER, "title": "A chapter", "doi": None, "publication_type": "book_chapter"},
        department=PHYS,
    )
    _record(world, EntryKind.PUBLICATION, {**PAPER, "doi": "10.1000/old"}, period=Period(2026, 3))
    talk = {"title": "AfriChem", "scope": "local", "role": "presented"}
    _record(world, EntryKind.CONFERENCE, talk)
    _record(world, EntryKind.PLAN, {"description": "Hold a departmental seminar"})


def _report(world: World, who=None):
    quarter = world.service.quarter(who or world.dean, Q4)
    return build_report(quarter, SCHOOL.name, date(2026, 12, 8), 2)


def test_all_four_formats_hold_every_figure_and_record_of_the_report(world: World) -> None:
    _full_quarter(world)
    report = _report(world)
    texts = {name: _squeezed(read(WRITERS[name](report))) for name, read in READERS.items()}
    for part in report.summary:  # the dashboard: in every file, the slides included
        rows = part.table.rows if part.table else []
        cells = [cell for row in rows for cell in row]
        cells += [line for _, lines in part.lists for line in lines]
        for name, text in texts.items():
            for cell in cells:
                assert _squeezed(cell) in text, (name, part.title, cell)
    for part in report.parts:  # the form's parts: in Word, PDF and Excel
        rows = part.table.rows if part.table else []
        cells = [cell for row in rows for cell in row]
        cells += [line for _, lines in part.lists for line in lines]
        for name in ("docx", "pdf", "xlsx"):
            assert _squeezed(part.title) in texts[name], (name, part.title)
            for cell in cells:
                assert _squeezed(cell) in texts[name], (name, part.title, cell)
    for part in report.board:  # the Research Board's tables: in the slides
        for row in part.table.rows if part.table else []:
            for cell in row:
                assert _squeezed(cell) in texts["pptx"], (part.title, cell)


def test_every_figure_the_dashboard_shows_is_in_every_export(world: World) -> None:
    _full_quarter(world)
    figures = summarise(world.service.quarter(world.dean, Q4))
    shown = [
        *(f"{h['label']} {h['value']} {h['note']}" for h in figures["headline"]),
        *(f"{f['label']} {f['value']}" for f in figures["funding_facts"]),
        *figures["follow_up"],
        *(f"{row['label']} {row['current']}" for row in figures["activity"]),
        *(f"{row['label']} {row['female']} {row['male']}" for row in figures["staffing"]["ranks"]),
        *(f"{row['label']} {row['count']}" for row in figures["publications_by_type"]),
        *(d["name"] for d in figures["departments"]),
    ]
    for name, read in READERS.items():
        text = _squeezed(read(world.service.export(world.dean, Q4, name)))
        for words in shown:
            for word in words.split():
                assert _squeezed(word) in text, (name, words)


def test_the_workbook_has_a_summary_then_a_sheet_for_each_part(world: World) -> None:
    hostile = '=HYPERLINK("http://evil.example","x")'
    _record(world, EntryKind.PROJECT, {**PROJECT, "title": hostile})
    _record(world, EntryKind.STAFFING, STAFFING)
    book = load_workbook(io.BytesIO(world.service.export(world.dean, Q4, "xlsx")))
    assert book.sheetnames == [
        "Summary",
        "Part A",
        "Part B",
        "Part C",
        "Part C grants",
        "Part E",
        "Part F",
        "Part G",
        "Part H",
        "Part I",
        "Part J",
        "Theses",
        "Other publications",
        "Plans",
    ]
    assert book["Part A"]["A1"].value == "Part A: Summary of current staffing levels"
    cells = [c for row in book["Part C"].iter_rows() for c in row if c.value == hostile]
    assert cells
    assert all(c.data_type == "s" for c in cells)
    assert book["Part A"]["B3"].value == 1  # a whole number is a number
    assert book["Summary"]._images  # the charts sit beside their tables


def test_the_pdf_is_read_only_and_readable(world: World) -> None:
    _full_quarter(world)
    content = world.service.export(world.dean, Q4, "pdf")
    assert content.startswith(b"%PDF")
    reader = PdfReader(io.BytesIO(content))
    assert reader.is_encrypted
    assert reader.decrypt("")
    assert not reader.user_access_permissions & UserAccessPermissions.MODIFY
    assert reader.user_access_permissions & UserAccessPermissions.PRINT
    text = _pdf_text(content)
    assert "Part A: Summary of current staffing levels" in text
    assert "Part D:" not in text


def test_the_slides_follow_the_research_board_presentation(world: World) -> None:
    _full_quarter(world)
    show = Presentation(io.BytesIO(world.service.export(world.dean, Q4, "pptx")))
    titles = [slide.shapes.title.text for slide in show.slides]
    assert titles == [
        "Research progress report\n4th quarter 2026",
        "Outline",
        "Key figures",
        "Staff and postgraduate students",
        "Staff and postgraduate students: by department",
        "Research activity",
        "Publications and dissemination",
        "Publications and dissemination: by department",
        "Research projects and funding",
        "Research projects and funding: by department",
        "Grants, patents and funding",
        "Departments",
        "Challenges",
        "Way forward",
        "Thank you",
    ]
    assert "Assistant Dean (Research)" in _slide_text(_bytes(show))
    charts = list(show.slides)[1:]  # the cover's one picture is the crest
    pictures = [s for slide in charts for s in slide.shapes if s.shape_type == 13]
    assert len(pictures) == 4  # staffing, radar, donut and columns


def _bytes(show) -> bytes:
    buffer = io.BytesIO()
    show.save(buffer)
    return buffer.getvalue()


def test_each_chart_is_drawn_and_the_radar_shares_one_scale(world: World) -> None:
    _full_quarter(world)
    report = _report(world)
    assert [(c.key, c.kind) for c in report.charts] == [
        ("activity", "radar"),
        ("staffing", "diverging"),
        ("publications", "donut"),
        ("projects", "stacked_columns"),
    ]
    for chart in report.charts:
        assert charts.render(chart).startswith(b"\x89PNG")
    assert charts._nice_ceiling(0) == 1
    assert charts._nice_ceiling(7) == 10
    assert charts._nice_ceiling(12) == 20
    assert charts._nice_ceiling(50) == 50


def test_an_empty_quarter_still_exports_without_charts_it_cannot_draw(world: World) -> None:
    report = _report(world)
    assert [c.key for c in report.charts] == ["activity"]  # nothing else to draw
    for name, read in READERS.items():
        text = read(WRITERS[name](report))
        assert "Nothing to follow up." in text or "No approved staffing return" in text, name


def test_staff_are_counted_as_female_and_male(world: World) -> None:
    _record(world, EntryKind.STAFFING, STAFFING)
    report = _report(world)
    assert [s.name for s in report.charts[1].series] == ["Female", "Male"]
    for name, read in READERS.items():
        text = read(world.service.export(world.dean, Q4, name))
        assert "Female" in text, name
        assert "Male" in text, name
        assert not re.search(r"\b(Women|Men|women|men)\b", text), name


def test_equipment_is_no_longer_collected(world: World, api) -> None:
    with pytest.raises(ValueError, match="is not a valid EntryKind"):
        world.create(kind=EntryKind("equipment"), data={})
    _, admin, _, _ = api
    body = {
        "year": 2026,
        "quarter": 4,
        "department_id": CHEM.unit_id,
        "kind": "equipment",
        "data": {"name": "Microscope", "quantity": 1, "status": "functional"},
    }
    assert admin.post("/api/reporting/entries", json=body).status_code == 422
    figures = admin.get("/api/reporting/summary", params={"year": 2026, "quarter": 4}).json()
    assert "equipment" not in figures
    assert "equipment_down" not in figures["attention"]


@sqlite_only
def test_equipment_recorded_before_is_left_in_the_store_unread(world: World) -> None:
    entry = world.create()
    with sqlite3.connect(world.path) as con:
        row = con.execute("SELECT * FROM entries WHERE entry_id = ?", [entry.entry_id]).fetchone()
        con.execute(
            f"INSERT INTO entries VALUES ({', '.join('?' * len(row))})",
            ["old-equipment", *row[1:5], "equipment", *row[6:9], "equipment:oven", *row[10:]],
        )
    assert [e.entry_id for e in world.service.entries(world.author)] == [entry.entry_id]
    with sqlite3.connect(world.path) as con:  # kept, not deleted
        assert con.execute("SELECT count(*) FROM entries").fetchone()[0] == 2


def test_the_api_offers_the_four_formats(api) -> None:
    _, admin, _, _ = api
    types = {
        "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "pdf": "application/pdf",
        "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }
    for name, media_type in types.items():
        response = admin.get(
            "/api/reporting/export", params={"year": 2026, "quarter": 4, "format": name}
        )
        assert response.status_code == 200, name
        assert response.headers["content-type"] == media_type
        assert response.headers["content-disposition"].endswith(f'-2026-Q4.{name}"')


# --- annual reports and the university heading (ADR-035) ------------------------------------------

Y2026 = ReportingYear(2026)


def test_a_reporting_year_names_itself_and_knows_the_year_before() -> None:
    assert (Y2026.key, Y2026.name, Y2026.label) == ("2026", "2026", "Year 2026")
    assert Y2026.previous() == ReportingYear(2025)
    assert ReportingYear(2020).previous() is None
    assert Y2026.periods() == [Period(2026, q) for q in (1, 2, 3, 4)]
    assert Y2026.last_day() == date(2026, 12, 31)
    assert (Q4.key, Q4.name, Q4.label) == ("2026-Q4", "Q4 2026", "4th quarter 2026")
    with pytest.raises(ValueError, match="2020"):
        ReportingYear(2019)


def test_a_year_covers_its_four_quarters_and_compares_with_the_year_before(world: World) -> None:
    for quarter in (1, 3, 4):
        paper = {**PAPER, "title": f"Paper of Q{quarter}", "doi": f"10.1000/q{quarter}"}
        _record(world, EntryKind.PUBLICATION, paper, period=Period(2026, quarter))
    _record(world, EntryKind.PUBLICATION, {**PAPER, "doi": "10.1000/old"}, period=Period(2025, 2))
    year = world.service.year(world.dean, Y2026)
    figures = summarise(year)
    [publications] = [row for row in figures["activity"] if row["kind"] == "publication"]
    assert (publications["current"], publications["previous"]) == (3, 1)
    assert figures["headline"][0]["note"] == "+2 on 2025"
    report = build_report(year, SCHOOL.name, date(2026, 12, 31), 2)
    assert report.period == "Year 2026"
    assert "Paper of Q1" in _word_text(to_docx(report))


def test_an_activity_reported_in_two_quarters_counts_once_in_the_year(world: World) -> None:
    _record(world, EntryKind.PUBLICATION, PAPER, period=Period(2026, 3))
    _record(world, EntryKind.PUBLICATION, PAPER, period=Q4)
    [publications] = [
        row
        for row in summarise(world.service.year(world.dean, Y2026))["activity"]
        if row["kind"] == "publication"
    ]
    assert publications["current"] == 1


def test_a_year_takes_each_departments_latest_staffing_return_not_their_sum(world: World) -> None:
    _record(world, EntryKind.STAFFING, STAFFING, period=Period(2026, 2))
    _record(world, EntryKind.STAFFING, {**STAFFING, "professors_female": 3}, period=Q4)
    by_year = summarise(world.service.year(world.dean, Y2026))["staffing"]
    by_quarter = summarise(world.service.quarter(world.dean, Q4))["staffing"]
    assert by_year == by_quarter  # the year ends with Q4's return, counted once


def _heading_runs_docx(content: bytes) -> list:
    document = Document(io.BytesIO(content))
    return [r for p in document.paragraphs for r in p.runs if r.text == letterhead.UNIVERSITY]


@pytest.mark.parametrize("annual", [False, True])
def test_every_report_is_headed_by_the_university_in_times_new_roman_16(
    world: World, annual: bool
) -> None:
    _full_quarter(world)
    covered = (
        world.service.year(world.dean, Y2026) if annual else world.service.quarter(world.dean, Q4)
    )
    report = build_report(covered, SCHOOL.name, date(2026, 12, 31), 2)

    word = to_docx(report)
    [run] = _heading_runs_docx(word)
    assert (run.font.name, run.font.size.pt, run.bold) == ("Times New Roman", 16, True)
    assert Document(io.BytesIO(word)).inline_shapes  # the crest

    slides = Presentation(io.BytesIO(to_pptx(report)))
    cover = slides.slides[0]
    runs = [
        r
        for shape in cover.shapes
        if shape.has_text_frame
        for p in shape.text_frame.paragraphs
        for r in p.runs
        if r.text == letterhead.UNIVERSITY
    ]
    assert [(r.font.name, r.font.size.pt, r.font.bold) for r in runs] == [
        ("Times New Roman", 16, True)
    ]
    assert any(shape.shape_type == 13 for shape in cover.shapes)  # 13: a picture

    sheet = load_workbook(io.BytesIO(to_xlsx(report))).worksheets[0]
    cell = next(c for row in sheet.iter_rows() for c in row if c.value == letterhead.UNIVERSITY)
    assert (cell.font.name, cell.font.size, cell.font.bold) == ("Times New Roman", 16, True)
    assert sheet._images  # pyright: ignore[reportAttributeAccessIssue]  # the crest

    pdf = PdfReader(io.BytesIO(to_pdf(report)))
    if pdf.is_encrypted:
        pdf.decrypt("")
    first = pdf.pages[0]
    assert letterhead.UNIVERSITY in (first.extract_text() or "")
    fonts = first["/Resources"]["/Font"]  # pyright: ignore[reportIndexIssue]
    assert "/Times-Bold" in {font.get_object()["/BaseFont"] for font in fonts.values()}  # pyright: ignore[reportAttributeAccessIssue]
    assert first.images  # the crest


def test_the_crest_is_a_png_shipped_with_the_package() -> None:
    assert letterhead.crest_png().startswith(b"\x89PNG")
    assert (letterhead.FONT, letterhead.SIZE_PT) == ("Times New Roman", 16)


def test_an_annual_export_is_named_and_audited_as_the_year(world: World) -> None:
    _full_quarter(world)
    world.service.export(world.dean, Y2026, "pdf")
    event = world.service.audit(world.admin)[0]
    assert (event.action, event.entity_id) == ("EXPORT_REPORT", f"{SCHOOL.unit_id}:2026")


def test_annual_exports_over_the_api(api) -> None:
    _, admin, _, _ = api
    response = admin.get("/api/reporting/export", params={"year": 2026, "format": "xlsx"})
    assert response.status_code == 200, response.text
    assert response.headers["content-disposition"] == (
        'attachment; filename="research-report-2026.xlsx"'
    )
