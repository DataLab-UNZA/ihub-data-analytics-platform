"""Matching a reported publication against the harvested research data, and linking it (ADR-026).

The tiny mart's p2 ("Maternal health", 2020) is held by OpenAlex, the repository and ORCID; here
the repository dates it 2021 and ORCID calls it "Maternal health outcomes", so the sources
disagree. Alice Mwansa is the first author of p1, p2, p3 and p5.
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from ihub.api.app import create_app
from ihub.auth.errors import InvalidRequestError, PermissionDeniedError
from ihub.auth.models import Principal
from ihub.auth.rbac import Role
from ihub.reporting.matching import MartPublicationIndex, MatchQuery, surname
from ihub.reporting.models import Assignment, EntryKind, Period, Unit, UnitRole
from ihub.reporting.payloads import normalise_doi
from ihub.reporting.service import ReportingService, ResearchLookups
from tests import store_backends
from tests.auth_helpers import ADMIN as STAFF_ADMIN
from tests.auth_helpers import STAFF as STAFF_EMAIL
from tests.auth_helpers import make_harness

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")
Q4 = Period(2026, 4)


def person(name: str, role: Role = Role.MEMBER) -> Principal:
    return Principal(user_id=name, email=f"{name}@unza.ac.zm", role=role)


ADMIN = person("admin", Role.ADMIN)
AUTHOR = person("author")
COLLEAGUE = person("colleague")
HEAD = person("head", Role.UNIT_HEAD)


def _realistic_dois(con: duckdb.DuckDBPyConnection) -> None:
    con.execute("UPDATE marts.dim_publication SET doi = replace(doi, '10.1/', '10.1000/')")


@pytest.fixture
def older_db(insights_db: Path, tmp_path: Path) -> Path:
    """A mart built before ADR-026: the source records carry no title, DOI, year or venue."""
    db = tmp_path / "older.duckdb"
    shutil.copy(insights_db, db)
    with duckdb.connect(str(db)) as con:
        _realistic_dois(con)
    return db


@pytest.fixture
def match_db(older_db: Path, tmp_path: Path) -> Path:
    db = tmp_path / "match.duckdb"
    shutil.copy(older_db, db)
    with duckdb.connect(str(db)) as con:
        for column, kind in (("title", "VARCHAR"), ("doi", "VARCHAR"), ("year", "INT")):
            con.execute(f"ALTER TABLE marts.bridge_publication_source ADD COLUMN {column} {kind}")
        con.execute("ALTER TABLE marts.bridge_publication_source ADD COLUMN venue_name VARCHAR")
        con.execute(
            """
            UPDATE marts.bridge_publication_source AS b SET
                title = p.title, doi = p.doi, year = f.year_key,
                venue_name = nullif(v.venue_name, 'Unknown venue')
            FROM marts.dim_publication AS p
            JOIN marts.fact_publication AS f USING (publication_key)
            LEFT JOIN marts.dim_venue AS v USING (venue_key)
            WHERE p.publication_key = b.publication_key
            """
        )
        con.execute(
            "UPDATE marts.bridge_publication_source SET year = 2021, venue_name = NULL "
            "WHERE source_record_id = 'oai:rims:1/2'"
        )
        con.execute(
            "UPDATE marts.bridge_publication_source SET title = 'Maternal health outcomes!' "
            "WHERE source_record_id = '0000-0001:7'"
        )
        # A DOI only one source knows: the de-duplicated p3 has none.
        con.execute(
            "UPDATE marts.bridge_publication_source SET doi = '10.1000/C' "
            "WHERE source_record_id = 'W3'"
        )
    return db


def index(db: Path) -> MartPublicationIndex:
    return MartPublicationIndex(lambda: db)


# --- the search -------------------------------------------------------------------------------


def test_surnames_are_read_from_either_order_of_name() -> None:
    assert surname("Mwansa, Alice") == surname("Alice Mwánsa") == "mwansa"
    assert surname("") == ""


def test_a_doi_is_matched_first_and_every_source_is_shown(match_db: Path) -> None:
    result = index(match_db).match(MatchQuery(doi="10.1000/b", title="Something else entirely"))
    assert result.available
    assert result.searched == [
        "OpenAlex",
        "ORCID",
        "UNZA Institutional Repository (IRIMS)",
        "UNZA journals (OJS)",
    ]
    [found] = result.candidates
    assert (found.title, found.doi, found.year, found.basis) == (
        "Maternal health",
        "10.1000/b",
        2020,
        "doi",
    )
    assert found.publication_type == "journal_article"  # a "Review" in the mart
    assert found.authors == ["Alice Mwansa", "Bob Smith"]
    assert {(r.source_system, r.source_record_id) for r in found.records} == {
        ("openalex", "W2"),
        ("dspace_oai", "oai:rims:1/2"),
        ("orcid", "0000-0001:7"),
    }
    # Where the sources disagree, each value is listed with the sources that give it.
    assert found.differences["year"] == [
        {"value": 2020, "sources": ["OpenAlex", "ORCID"]},
        {"value": 2021, "sources": ["UNZA Institutional Repository (IRIMS)"]},
    ]
    assert [d["value"] for d in found.differences["title"]] == [
        "Maternal health",
        "Maternal health outcomes!",
    ]
    assert "venue" not in found.differences  # a source that gives no venue does not disagree
    assert "doi" not in found.differences


@pytest.mark.parametrize(
    "typed",
    [
        "10.1000/B",
        "https://doi.org/10.1000/b",
        "https://dx.doi.org/10.1000/b",
        "https://www.doi.org/10.1000/b",
        "doi.org/10.1000/b",
        "doi:10.1000/b",
        "DOI: 10.1000/b",
        "10.1000/b.",  # copied from the end of a reference
        "https://doi.org/10.1000%2Fb",  # copied from an address bar
        " 10.1000/b\u200b ",  # a hidden zero-width space from a web page
    ],
)
def test_a_doi_pasted_in_any_common_form_is_read_as_the_pipeline_reads_it(typed: str) -> None:
    # Typed and dropped DOIs must be read alike, or a typed DOI is silently ignored and
    # the search falls back to the title, offering a different publication.
    assert normalise_doi(typed) == "10.1000/b"


@pytest.mark.parametrize("typed", ["", "   ", "not a doi", "10.12/too-short-prefix"])
def test_text_that_is_not_a_doi_gives_none(typed: str) -> None:
    assert normalise_doi(typed) is None


def test_a_title_match_with_a_different_doi_is_not_offered(match_db: Path) -> None:
    # The title left over from a dropped PDF belongs to p1 (10.1000/a); the DOI typed is p2's.
    # Two different DOIs are two different works, so only p2 may be offered.
    result = index(match_db).match(MatchQuery(doi="10.1000/b", title="Malaria in Zambia"))
    assert [(c.doi, c.basis) for c in result.candidates] == [("10.1000/b", "doi")]
    assert result.doi_found is True


def test_an_unknown_doi_is_said_to_be_unknown_and_never_swapped_for_another(
    match_db: Path,
) -> None:
    result = index(match_db).match(MatchQuery(doi="10.1000/zzz", title="Malaria in Zambia"))
    assert result.doi_found is False
    assert result.candidates == []  # p1 has another DOI, so it cannot be this publication


def test_an_unknown_doi_still_offers_a_title_match_that_has_no_doi(match_db: Path) -> None:
    # p4 has no DOI anywhere, so it may be the same work: offered on its title alone.
    result = index(match_db).match(MatchQuery(doi="10.1000/zzz", title="100% sure_thing"))
    assert result.doi_found is False
    assert [c.title for c in result.candidates] == ["100% sure_thing"]


def test_without_a_doi_nothing_is_said_about_one(match_db: Path) -> None:
    assert index(match_db).match(MatchQuery(title="Malaria in Zambia")).doi_found is None


def test_a_doi_known_to_one_source_only_is_found(match_db: Path) -> None:
    [found] = index(match_db).match(MatchQuery(doi="10.1000/c")).candidates
    assert (found.basis, found.doi) == ("doi", None)
    assert found.differences == {}  # one source with a DOI, none without: nothing disagrees


@pytest.mark.parametrize(
    ("query", "basis", "other_author"),
    [
        (MatchQuery(title="MALARIA in zambia.", year=2019, first_author="Mwansa, A."),
         "title_year_author", False),
        (MatchQuery(title="Malaria in Zambia", year=2019), "title_year", False),
        (MatchQuery(title="Malaria in Zambia", year=2019, first_author="Banda"),
         "title_year", True),
        (MatchQuery(title="Malaria in Zambia", year=2024), "title", False),
        (MatchQuery(title="Malaria in Zambiaa", year=2020), "similar_title", False),
    ],
)  # fmt: skip
def test_titles_match_by_the_pipeline_rules(
    match_db: Path, query: MatchQuery, basis: str, other_author: bool
) -> None:
    [found] = index(match_db).match(query).candidates
    assert found.title == "Malaria in Zambia"
    assert (found.basis, found.other_first_author) == (basis, other_author)


@pytest.mark.parametrize(
    "query",
    [
        MatchQuery(title="Malaria in Zambiaa"),  # a similar title needs a year to compare
        MatchQuery(title="Malaria in Zambiaa", year=2023),  # and must be within a year of it
        MatchQuery(title="Maternal"),  # too short to search
        MatchQuery(title="A wholly different subject", year=2020),
        MatchQuery(doi="10.1000/nothing"),
        MatchQuery(),
    ],
)
def test_nothing_is_offered_without_a_close_match(match_db: Path, query: MatchQuery) -> None:
    result = index(match_db).match(query)
    assert result.available
    assert result.candidates == []


def test_a_source_with_no_records_is_named_as_not_searched(match_db: Path, tmp_path: Path) -> None:
    db = tmp_path / "no_ojs.duckdb"
    shutil.copy(match_db, db)
    with duckdb.connect(str(db)) as con:
        con.execute("DELETE FROM marts.bridge_publication_source WHERE source_system_key = 'sOJ'")
    result = index(db).match(MatchQuery(doi="10.1000/b"))
    assert "UNZA journals (OJS)" not in result.searched
    assert result.not_searched == ["UNZA journals (OJS)"]
    assert index(match_db).match(MatchQuery()).not_searched == []


def test_an_older_mart_is_still_searched_without_per_source_values(older_db: Path) -> None:
    [found] = index(older_db).match(MatchQuery(doi="10.1000/b")).candidates
    assert len(found.records) == 3
    assert {r.title for r in found.records} == {None}
    assert found.differences == {}


def test_without_research_data_the_search_says_so(tmp_path: Path) -> None:
    result = index(tmp_path / "missing.duckdb").match(MatchQuery(doi="10.1000/b"))
    assert (result.available, result.searched, result.candidates) == (False, [], [])


# --- the service ------------------------------------------------------------------------------


def make_service(tmp_path: Path, db: Path | None) -> ReportingService:
    service = ReportingService(
        store_backends.reporting_store(tmp_path),
        lambda: [SCHOOL, CHEM],
        lambda _: True,
        research=ResearchLookups(index=index(db)) if db else None,
    )
    for who, role in ((AUTHOR, UnitRole.CONTRIBUTOR), (COLLEAGUE, UnitRole.CONTRIBUTOR)):
        service.assign(ADMIN, Assignment(who.user_id, CHEM.unit_id, role))
    service.assign(ADMIN, Assignment(HEAD.user_id, CHEM.unit_id, UnitRole.HEAD))
    return service


@pytest.fixture
def service(tmp_path: Path, match_db: Path) -> ReportingService:
    return make_service(tmp_path, match_db)


def matches(service: ReportingService, query: MatchQuery, who: Principal = AUTHOR, **kw):
    return service.matches(who, period=Q4, department_id=CHEM.unit_id, query=query, **kw)


def create(service: ReportingService, data: dict, who: Principal = AUTHOR):
    return service.create(
        who, period=Q4, department_id=CHEM.unit_id, kind=EntryKind.PUBLICATION, data=data
    )


def maternal(**extra) -> dict:
    return {
        "title": "Maternal health",
        "publication_type": "journal_article",
        "year": 2020,
        **extra,
    }


LINK_W2 = {"records": [{"source_system": "openalex", "source_record_id": "W2"}]}


def test_only_staff_who_report_for_the_department_may_search(service) -> None:
    assert matches(service, MatchQuery(doi="10.1000/b"), HEAD)[0].candidates
    for outsider in (person("outsider"), ADMIN):
        with pytest.raises(PermissionDeniedError):
            matches(service, MatchQuery(doi="10.1000/b"), outsider)


def test_a_candidate_shows_the_record_that_already_reports_it(service) -> None:
    query = MatchQuery(doi="10.1000/b", title="Maternal health")
    result, existing, duplicates = matches(service, query)
    assert (existing, duplicates) == ({}, [])
    entry = create(service, maternal(doi="10.1000/b"))
    result, existing, duplicates = matches(service, query)
    assert existing == {0: entry.entry_id}
    assert duplicates == [{"entry_id": entry.entry_id, "reason": "doi", "mine": True}]
    # The record being edited is never its own duplicate.
    assert matches(service, query, editing=entry.entry_id)[1:] == ({}, [])


def test_a_colleagues_record_with_the_same_title_is_flagged(service) -> None:
    theirs = create(service, maternal(), COLLEAGUE)
    _, existing, duplicates = matches(service, MatchQuery(title="maternal  HEALTH", year=2020))
    assert duplicates == [{"entry_id": theirs.entry_id, "reason": "title", "mine": False}]
    assert existing == {0: theirs.entry_id}
    # Another quarter is another report.
    other = service.matches(
        AUTHOR,
        period=Period(2026, 3),
        department_id=CHEM.unit_id,
        query=MatchQuery(title="Maternal health"),
    )
    assert other[1:] == ({}, [])


def test_a_link_is_checked_and_its_address_comes_from_the_research_data(service) -> None:
    given = {
        "records": [
            {
                "source_system": "openalex",
                "source_record_id": "W2",
                "url": "https://elsewhere.example/x",
            },
            {"source_system": "orcid", "source_record_id": "0000-0001:7"},
            {"source_system": "openalex", "source_record_id": "W2"},
        ]
    }
    entry = create(service, maternal(doi="10.1000/b", source_match=given))
    assert entry.data["source_match"] == {
        "records": [
            {
                "source_system": "openalex",
                "source_record_id": "W2",
                "url": "https://openalex.org/W2",
            },
            {"source_system": "orcid", "source_record_id": "0000-0001:7", "url": None},
        ]
    }


@pytest.mark.parametrize(
    "link",
    [
        {"records": [{"source_system": "openalex", "source_record_id": "W999"}]},
        {"records": [{"source_system": "ojs", "source_record_id": "W2"}]},  # another source's id
    ],
)
def test_a_link_to_a_record_that_does_not_exist_is_refused(service, link: dict) -> None:
    with pytest.raises(InvalidRequestError) as refused:
        create(service, maternal(source_match=link))
    assert refused.value.reason == "match_not_found"


@pytest.mark.parametrize(
    "link",
    [
        {"records": []},
        {"records": [{"source_system": "scholar", "source_record_id": "x"}]},
        {"records": [{"source_system": "openalex", "source_record_id": " "}]},
        {"records": [{"source_system": "openalex", "source_record_id": "W2"}], "key": "p2"},
        {"publication_key": "p2"},
    ],
)
def test_a_link_must_name_source_records(service, link: dict) -> None:
    with pytest.raises(InvalidRequestError) as refused:
        create(service, maternal(source_match=link))
    assert refused.value.reason == "invalid_entry"


def test_without_research_data_a_link_cannot_be_made_but_entry_by_hand_can(tmp_path: Path) -> None:
    service = make_service(tmp_path, None)
    result, _, _ = matches(service, MatchQuery(doi="10.1000/b"))
    assert not result.available
    with pytest.raises(InvalidRequestError) as refused:
        create(service, maternal(source_match=LINK_W2))
    assert refused.value.reason == "match_unverifiable"
    assert create(service, maternal()).data["source_match"] is None


def test_a_returned_record_keeps_its_link_when_the_research_data_changes(service) -> None:
    entry = create(service, maternal(source_match=LINK_W2))
    entry = service.submit(AUTHOR, entry.entry_id, version=entry.version)
    entry = service.review(
        HEAD, entry.entry_id, version=entry.version, approve=False, note="Add the DOI"
    )
    service._index = index(Path("missing.duckdb"))  # the research data is being rebuilt
    kept = entry.data["source_match"]
    entry = service.update(
        AUTHOR,
        entry.entry_id,
        version=entry.version,
        data=maternal(doi="10.1000/b", source_match=kept),
    )
    assert entry.data["source_match"] == kept
    with pytest.raises(InvalidRequestError):  # a new link still has to be checked
        service.update(
            AUTHOR,
            entry.entry_id,
            version=entry.version,
            data=maternal(
                source_match={
                    "records": [{"source_system": "orcid", "source_record_id": "0000-0001:7"}]
                }
            ),
        )
    entry = service.update(AUTHOR, entry.entry_id, version=entry.version, data=maternal())
    assert entry.data["source_match"] is None  # removing a link needs no research data


def test_linking_and_approving_never_change_the_research_data(service, match_db: Path) -> None:
    before = hashlib.sha256(match_db.read_bytes()).hexdigest()
    calls = []
    real = service._index

    class Counting:
        def match(self, query):
            calls.append("match")
            return real.match(query)

        def records(self, refs):
            calls.append("records")
            return real.records(refs)

    service._index = Counting()
    entry = create(service, maternal(source_match=LINK_W2))
    assert calls == ["records"]
    entry = service.submit(AUTHOR, entry.entry_id, version=entry.version)
    entry = service.review(HEAD, entry.entry_id, version=entry.version, approve=True)
    assert calls == ["records"]  # approval is a reporting decision: the research data is not asked
    assert entry.data["source_match"]["records"][0]["source_record_id"] == "W2"
    assert hashlib.sha256(match_db.read_bytes()).hexdigest() == before


# --- the API ----------------------------------------------------------------------------------


@pytest.fixture
def api(match_db: Path, tmp_path: Path):
    h = make_harness(tmp_path)
    admin_token = h.sign_in_by_email(STAFF_ADMIN).access_token
    staff_token = h.sign_in_by_email(STAFF_EMAIL).access_token
    service = ReportingService(
        store_backends.reporting_store(tmp_path / "api"),
        lambda: [SCHOOL, CHEM],
        lambda _: True,
        research=ResearchLookups(index=index(match_db)),
    )
    app = create_app(
        lambda: match_db,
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


def test_matches_over_the_api(api) -> None:
    anonymous, admin, staff, staff_principal = api
    path = "/api/reporting/matches"
    params = {"year": 2026, "quarter": 4, "department_id": CHEM.unit_id}
    wanted = {**params, "doi": "https://doi.org/10.1000/B", "title": "Maternal health"}
    assert anonymous.get(path, params=wanted).status_code == 401
    assert staff.get(path, params=wanted).status_code == 403  # on no department yet
    grant = {"user_id": staff_principal.user_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    assert admin.post("/api/reporting/assignments", json=grant).status_code == 204
    found = staff.get(path, params=wanted)
    assert found.status_code == 200
    body = found.json()
    assert body["available"]
    assert body["possible_duplicates"] == []
    assert len(body["searched"]) == 4
    [candidate] = body["candidates"]
    assert candidate["basis"] == "doi"
    assert candidate["existing_entry_id"] is None
    assert {r["source_record_id"] for r in candidate["records"]} == {
        "W2",
        "oai:rims:1/2",
        "0000-0001:7",
    }
    assert "publication_key" not in str(body)  # no unstable mart key leaves the API
    created = staff.post(
        "/api/reporting/entries",
        json={
            "year": 2026,
            "quarter": 4,
            "department_id": CHEM.unit_id,
            "kind": "publication",
            "data": maternal(doi="10.1000/b", source_match=LINK_W2),
        },
    )
    assert created.status_code == 201, created.text
    again = staff.get(path, params=wanted).json()
    assert again["candidates"][0]["existing_entry_id"] == created.json()["entry_id"]
    assert again["possible_duplicates"][0]["reason"] == "doi"
    assert body["doi_status"] == "found"
    assert staff.get(path, params={**params, "publication_year": 1800}).status_code == 422
    assert staff.get(path, params={**params, "title": "x" * 501}).status_code == 422


def test_the_api_says_whether_the_doi_typed_was_found(api) -> None:
    _, admin, staff, staff_principal = api
    grant = {"user_id": staff_principal.user_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    assert admin.post("/api/reporting/assignments", json=grant).status_code == 204
    params = {"year": 2026, "quarter": 4, "department_id": CHEM.unit_id}

    def status(doi: str) -> str:
        response = staff.get("/api/reporting/matches", params={**params, "doi": doi})
        assert response.status_code == 200, response.text
        return response.json()["doi_status"]

    assert status("doi.org/10.1000/b") == "found"
    assert status("10.1000/zzz") == "not_found"
    assert status("not a doi") == "invalid"
    assert status("") == "none"
