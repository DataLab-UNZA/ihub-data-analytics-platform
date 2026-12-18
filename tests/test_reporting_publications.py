"""Publications in quarterly reporting: the details of each kind of publication, and its authors
in order. Nothing here calls a live service."""

from __future__ import annotations

import shutil
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from ihub.api.app import create_app
from ihub.auth.errors import InvalidRequestError, PermissionDeniedError
from ihub.auth.models import Principal
from ihub.auth.rbac import Role
from ihub.reporting import payloads
from ihub.reporting.models import Assignment, EntryKind, EntryStatus, Period, Unit, UnitRole
from ihub.reporting.payloads import TYPE_FIELDS, PublicationType
from ihub.reporting.report import citation
from ihub.reporting.service import ReportingService, ResearchLookups
from ihub.reporting.suggestions import AuthorSuggestion, mart_author_finder
from ihub.reporting.summary import PUBLICATION_LABELS
from tests import store_backends
from tests.auth_helpers import ADMIN as STAFF_ADMIN
from tests.auth_helpers import STAFF as STAFF_EMAIL
from tests.auth_helpers import make_harness

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")
Q4 = Period(2026, 4)
Q4_END = date(2026, 12, 31)


def person(name: str, role: Role = Role.MEMBER) -> Principal:
    return Principal(user_id=name, email=f"{name}@unza.ac.zm", role=role)


ADMIN = person("admin", Role.ADMIN)
AUTHOR = person("author")
HEAD = person("head", Role.UNIT_HEAD)


@pytest.fixture
def service(tmp_path: Path) -> ReportingService:
    service = ReportingService(
        store_backends.reporting_store(tmp_path), lambda: [SCHOOL, CHEM], lambda _: True
    )
    service.assign(ADMIN, Assignment(AUTHOR.user_id, CHEM.unit_id, UnitRole.CONTRIBUTOR))
    service.assign(ADMIN, Assignment(HEAD.user_id, CHEM.unit_id, UnitRole.HEAD))
    return service


def create(service: ReportingService, data: dict):
    return service.create(
        AUTHOR, period=Q4, department_id=CHEM.unit_id, kind=EntryKind.PUBLICATION, data=data
    )


def publication(kind: str = "journal_article", **details) -> dict:
    return {"title": "A study of Zambian rivers", "publication_type": kind, "year": 2026, **details}


# --- the details of each kind ----------------------------------------------------------------

EXAMPLES = {
    "journal_article": {
        "journal": "Medical Journal of Zambia",
        "volume": "12",
        "issue": "3",
        "pages": "45-67",
        "publisher": "UNZA Press",
    },
    "book": {
        "publisher": "UNZA Press",
        "isbn": "9789982031234",
        "edition": "2nd",
        "volume": "1",
        "pages": "320",
    },
    "book_chapter": {
        "book_title": "Soils of Zambia",
        "editors": "C. Phiri and B. Mainza",
        "volume": "2",
        "pages": "10-30",
        "publisher": "UNZA Press",
        "isbn": "9789982031234",
    },
    "conference_paper": {
        "conference_name": "Zambia Engineering Conference",
        "proceedings_title": "Proceedings of ZEC 2026",
        "conference_location": "Lusaka",
        "volume": "4",
        "issue": "1",
        "pages": "1-8",
        "publisher": "ZEC",
    },
    "thesis": {"institution": "University of Zambia"},
    "other": {"publisher": "Ministry of Health"},
}


def test_every_kind_has_an_example_of_all_its_details() -> None:
    assert {PublicationType(kind): set(details) for kind, details in EXAMPLES.items()} == {
        kind: set(fields) for kind, fields in TYPE_FIELDS.items()
    }


@pytest.mark.parametrize("kind", EXAMPLES)
def test_each_kind_of_publication_keeps_its_own_details(service, kind: str) -> None:
    saved = create(service, publication(kind, **EXAMPLES[kind])).data
    for name, value in EXAMPLES[kind].items():
        assert saved[name] == value


@pytest.mark.parametrize(
    ("kind", "stray"),
    [
        ("book", {"journal": "The Lancet"}),
        ("journal_article", {"isbn": "9789982031234"}),
        ("journal_article", {"book_title": "Soils of Zambia"}),
        ("book", {"conference_name": "ZEC"}),
        ("other", {"volume": "3"}),
        ("conference_paper", {"edition": "2nd"}),
        ("book", {"issue": "3"}),
        ("other", {"pages": "1-2"}),
        ("thesis", {"publisher": "UNZA Press"}),
        ("journal_article", {"institution": "UNZA"}),
    ],
)
def test_details_of_another_kind_are_refused(service, kind: str, stray: dict) -> None:
    with pytest.raises(InvalidRequestError, match=next(iter(stray))):
        create(service, publication(kind, **stray))
    assert service.entries(AUTHOR) == []


def test_blank_details_of_another_kind_are_not_an_error(service) -> None:
    saved = create(service, publication("book", journal="", volume="", isbn=None)).data
    assert saved["journal"] == ""
    assert saved["isbn"] is None


def test_a_publication_saved_before_these_details_is_still_valid() -> None:
    old = {
        "title": "Old",
        "publication_type": "journal_article",
        "year": 2025,
        "doi": "10.1371/journal.pone.0352400",
        "url": None,
        "citation": "",
    }
    parsed = payloads.parse(EntryKind.PUBLICATION, old)
    assert parsed.authors == []
    assert parsed.journal == ""
    assert payloads.dedupe_key(parsed) == "doi:10.1371/journal.pone.0352400"  # unchanged rule


def test_the_date_published_is_optional_and_must_fall_in_the_year(service) -> None:
    saved = create(service, publication(publication_date="2026-11-03")).data
    assert saved["publication_date"] == "2026-11-03"
    assert create(service, publication(title="No date")).data["publication_date"] is None
    with pytest.raises(InvalidRequestError, match="not in the year"):
        create(service, publication(title="Wrong year", publication_date="2025-12-31"))


@pytest.mark.parametrize(
    ("given", "stored"),
    [("978-9982-03-123-4", "9789982031234"), ("ISBN 0-306-40615-2", "0306406152")],
)
def test_isbns_are_stored_as_digits(service, given: str, stored: str) -> None:
    assert create(service, publication("book", isbn=given)).data["isbn"] == stored


@pytest.mark.parametrize(
    "bad",
    [
        {"isbn": "12345"},
        {"volume": "x" * 51},
        {"authors": [{"name": "   "}]},
        {"authors": [{"name": "Alice Mwansa", "orcid": "1234"}]},
        {"authors": [{"name": "Alice Mwansa", "user_id": "someone"}]},  # unknown field
        {"authors": [{"name": f"Author {n}"} for n in range(201)]},
    ],
)
def test_bad_details_are_refused(bad: dict) -> None:
    kind = "book" if "isbn" in bad else "journal_article"
    with pytest.raises(ValidationError):
        payloads.parse(EntryKind.PUBLICATION, publication(kind, **bad))


# --- authors ---------------------------------------------------------------------------------


def test_authors_keep_their_order_and_need_not_be_in_the_system(service) -> None:
    authors = [
        {"name": "Zed Outsider"},  # nobody iHub knows: still allowed
        {"name": "Alice Mwansa", "orcid": "https://orcid.org/0000-0002-1825-0097"},
        {"name": "  Bob\x00 Smith "},
    ]
    saved = create(service, publication(authors=authors)).data["authors"]
    assert saved == [
        {"name": "Zed Outsider", "orcid": None},
        {"name": "Alice Mwansa", "orcid": "0000-0002-1825-0097"},
        {"name": "Bob Smith", "orcid": None},
    ]


def test_reordering_authors_is_an_ordinary_edit(service) -> None:
    first = [{"name": "Alice Mwansa"}, {"name": "Bob Smith"}, {"name": "Chanda Banda"}]
    entry = create(service, publication(authors=first))
    moved = {**entry.data, "authors": [first[2], first[0], first[1]]}
    changed = service.update(AUTHOR, entry.entry_id, version=entry.version, data=moved)
    assert [a["name"] for a in changed.data["authors"]] == [
        "Chanda Banda",
        "Alice Mwansa",
        "Bob Smith",
    ]
    removed = {**changed.data, "authors": changed.data["authors"][1:]}
    after = service.update(AUTHOR, entry.entry_id, version=changed.version, data=removed)
    assert [a["name"] for a in after.data["authors"]] == ["Alice Mwansa", "Bob Smith"]
    events = [e for e in service.audit(ADMIN, entry.entry_id) if e.action == "UPDATE"]
    assert len(events) == 2  # each change audited with before and after


def test_the_details_go_through_review_unchanged(service) -> None:
    entry = create(
        service, publication(authors=[{"name": "Alice Mwansa"}], **EXAMPLES["journal_article"])
    )
    submitted = service.submit(AUTHOR, entry.entry_id, version=entry.version)
    approved = service.review(HEAD, entry.entry_id, version=submitted.version, approve=True)
    assert approved.status is EntryStatus.APPROVED
    assert approved.data == entry.data


def test_reports_still_build_a_citation(service) -> None:
    saved = create(service, publication(**EXAMPLES["journal_article"])).data
    assert citation(saved).startswith("A study of Zambian rivers (2026).")


def test_a_thesis_is_counted_and_listed_in_the_reports(service) -> None:
    from ihub.reporting.report import build_report
    from ihub.reporting.summary import summarise

    entry = create(
        service,
        publication("thesis", title="Soil carbon in Zambia", institution="University of Zambia"),
    )
    submitted = service.submit(AUTHOR, entry.entry_id, version=entry.version)
    service.review(HEAD, entry.entry_id, version=submitted.version, approve=True)
    quarter = service.quarter(HEAD, Q4)
    by_type = {row["type"]: row for row in summarise(quarter)["publications_by_type"]}
    assert by_type["thesis"] == {"type": "thesis", "label": "Thesis", "count": 1}
    report = build_report(quarter, SCHOOL.name, Q4_END, 1)
    theses = next(part for part in report.parts if part.title == "Theses")
    assert "Soil carbon in Zambia" in str(theses)


def test_the_other_kind_is_drawn_neutral_and_never_shares_a_colour() -> None:
    from ihub.reporting import charts

    assert charts.OTHER not in charts.PALETTE
    labels = list(PUBLICATION_LABELS.values())
    named = [label for label in labels if label != charts.OTHER_LABEL]
    assert len(named) <= len(charts.PALETTE)  # each named kind has its own checked colour
    assert labels[-1] == charts.OTHER_LABEL


# --- author suggestions (step 2) -------------------------------------------------------------


@pytest.fixture
def authors_db(insights_db: Path, tmp_path: Path) -> Path:
    """The tiny mart's authors (Alice Mwansa at UNZA with an ORCID iD, Bob Smith elsewhere),
    plus a placeholder, an accented name and a second record of the same name."""
    db = tmp_path / "authors.duckdb"
    shutil.copy(insights_db, db)
    with duckdb.connect(str(db)) as con:
        con.execute(
            "INSERT INTO marts.dim_author VALUES "
            "('none','No author listed',NULL,NULL,NULL,NULL,true,0,0),"
            "('a3','Mwansa Chileshe',NULL,NULL,NULL,NULL,false,1,1),"
            "('a4','Bwalya Mwánsa',NULL,NULL,NULL,NULL,true,1,1),"
            "('a5','Bob Smith','0000-0002-1825-0097',NULL,NULL,NULL,false,1,1)"
        )
    return db


def test_authors_are_suggested_from_the_research_data(authors_db: Path) -> None:
    find = mart_author_finder(lambda: authors_db)
    found = find("mwan")
    # UNZA's authors first, then names that start with the text, then the rest.
    assert [a.name for a in found] == ["Alice Mwansa", "Bwalya Mwánsa", "Mwansa Chileshe"]
    assert found[0] == AuthorSuggestion("Alice Mwansa", "0000-0001", True)
    assert [a.name for a in find("  MWÁNSA ")] == [a.name for a in found]  # case and accents
    assert find("bob smith") == [AuthorSuggestion("Bob Smith", "0000-0002-1825-0097", False)]


@pytest.mark.parametrize("text", ["", "a", " m ", "no author", "100%_", "%", "_"])
def test_nothing_is_suggested_for_short_text_patterns_or_placeholders(
    authors_db: Path, text: str
) -> None:
    assert mart_author_finder(lambda: authors_db)(text) == []


def test_without_research_data_nothing_is_suggested_and_names_can_still_be_typed(
    tmp_path: Path,
) -> None:
    find = mart_author_finder(lambda: tmp_path / "missing.duckdb")
    assert find("mwansa") == []
    service = ReportingService(
        store_backends.reporting_store(tmp_path),
        lambda: [SCHOOL, CHEM],
        lambda _: True,
        research=ResearchLookups(find_authors=find),
    )
    service.assign(ADMIN, Assignment(AUTHOR.user_id, CHEM.unit_id, UnitRole.CONTRIBUTOR))
    assert service.author_suggestions(AUTHOR, "mwansa") == []
    entry = service.create(
        AUTHOR,
        period=Q4,
        department_id=CHEM.unit_id,
        kind=EntryKind.PUBLICATION,
        data=publication(authors=[{"name": "Somebody New"}]),
    )
    assert entry.data["authors"] == [{"name": "Somebody New", "orcid": None}]


def test_only_staff_who_report_are_offered_authors(service, authors_db: Path) -> None:
    asked = []

    def find(text: str) -> list[AuthorSuggestion]:
        asked.append(text)
        return mart_author_finder(lambda: authors_db)(text)

    service._find_authors = find
    assert service.author_suggestions(AUTHOR, "mwan")[0].name == "Alice Mwansa"
    assert service.author_suggestions(HEAD, "mwan")  # heads report too
    with pytest.raises(PermissionDeniedError):
        service.author_suggestions(person("outsider"), "mwan")
    with pytest.raises(PermissionDeniedError):
        service.author_suggestions(ADMIN, "mwan")  # an administrator reports for no department
    service.author_suggestions(AUTHOR, "x" * 500)
    assert asked == ["mwan", "mwan", "x" * 100]  # nothing asked for the refused; text is capped


@pytest.fixture
def api(authors_db: Path, tmp_path: Path):
    h = make_harness(tmp_path)
    admin_token = h.sign_in_by_email(STAFF_ADMIN).access_token
    staff_token = h.sign_in_by_email(STAFF_EMAIL).access_token
    service = ReportingService(
        store_backends.reporting_store(tmp_path / "api"),
        lambda: [SCHOOL, CHEM],
        lambda _: True,
        research=ResearchLookups(find_authors=mart_author_finder(lambda: authors_db)),
    )
    app = create_app(
        lambda: authors_db,
        auth_service=lambda: h.service,
        require_sign_in=True,
        reporting_service=lambda: service,
    )

    def client(token: str | None = None) -> TestClient:
        c = TestClient(app)
        if token:
            c.headers["Authorization"] = f"Bearer {token}"
        return c

    return client(), client(admin_token), client(staff_token), h.service.principal(staff_token)


def test_author_suggestions_over_the_api(api) -> None:
    anonymous, admin, staff, staff_principal = api
    path = "/api/reporting/authors"
    assert anonymous.get(path, params={"q": "mwan"}).status_code == 401
    assert staff.get(path, params={"q": "mwan"}).status_code == 403  # on no department yet
    grant = {"user_id": staff_principal.user_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    assert admin.post("/api/reporting/assignments", json=grant).status_code == 204
    found = staff.get(path, params={"q": "mwan"})
    assert found.status_code == 200
    assert found.json()[0] == {"name": "Alice Mwansa", "orcid": "0000-0001", "unza": True}
    assert staff.get(path, params={"q": "x" * 101}).status_code == 422
