"""Reading a publication's details from its PDF, for staff to review (ADR-027).

The PDFs are made here: reportlab writes the page text and document properties, and pypdf adds
the XMP metadata publishers embed. Nothing is fetched and no PDF is committed.
"""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pypdf import PdfReader, PdfWriter
from pypdf.generic import DecodedStreamObject, NameObject
from reportlab.pdfgen import canvas

from ihub.api.app import create_app
from ihub.auth.errors import InvalidRequestError, PermissionDeniedError
from ihub.auth.models import Principal
from ihub.auth.rbac import Role
from ihub.reporting.models import Assignment, Unit, UnitRole
from ihub.reporting.pdf_details import FIRST_PAGES, MAX_PDF_BYTES, PROPERTIES, XMP, extract
from ihub.reporting.service import ReportingService
from tests import store_backends
from tests.auth_helpers import ADMIN as STAFF_ADMIN
from tests.auth_helpers import STAFF as STAFF_EMAIL
from tests.auth_helpers import make_harness

SCHOOL = Unit("unza/nas", "School of Natural and Applied Sciences", "school", "unza/nas")
CHEM = Unit("unza/nas/chemistry", "Pure and Applied Chemistry", "department", "unza/nas")

XMP_ARTICLE = """<?xpacket begin="" id="W5M0MpCehiHzreSzNTczkc9d"?>
<x:xmpmeta xmlns:x="adobe:ns:meta/">
 <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">
  <rdf:Description rdf:about=""
    xmlns:dc="http://purl.org/dc/elements/1.1/"
    xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/"
    prism:volume="47" prism:number="2">
   <dc:title><rdf:Alt><rdf:li xml:lang="x-default">Groundwater lead in Kabwe &amp; Makululu</rdf:li></rdf:Alt></dc:title>
   <dc:creator><rdf:Seq><rdf:li>Alice Mwansa</rdf:li><rdf:li>Chileshe Banda</rdf:li></rdf:Seq></dc:creator>
   <dc:identifier>doi:10.2166/WH.2025.343</dc:identifier>
   <prism:publicationName>Journal of Water and Health</prism:publicationName>
   <prism:startingPage>101</prism:startingPage>
   <prism:endingPage>115</prism:endingPage>
   <prism:coverDate>2025-03-01</prism:coverDate>
  </rdf:Description>
 </rdf:RDF>
</x:xmpmeta>
<?xpacket end="w"?>"""  # noqa: E501


def make_pdf(
    lines: list[str] = (),
    *,
    title: str | None = None,
    author: str | None = None,
    xmp: str | None = None,
    password: str | None = None,
    pages: int = 1,
) -> bytes:
    out = io.BytesIO()
    page = canvas.Canvas(out)
    if title is not None:
        page.setTitle(title)
    if author is not None:
        page.setAuthor(author)
    for _ in range(pages):
        y = 800
        for line in lines:
            page.drawString(72, y, line)
            y -= 16
        page.showPage()
    page.save()
    if xmp is None and password is None:
        return out.getvalue()
    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(out.getvalue())))
    if xmp is not None:
        stream = DecodedStreamObject()
        stream.set_data(xmp.encode())
        stream[NameObject("/Type")] = NameObject("/Metadata")
        stream[NameObject("/Subtype")] = NameObject("/XML")
        writer._root_object[NameObject("/Metadata")] = writer._add_object(stream)
    if password is not None:
        writer.encrypt(password)
    result = io.BytesIO()
    writer.write(result)
    return result.getvalue()


def proposed(data: bytes) -> dict[str, tuple]:
    return {p.field: (p.value, p.source) for p in extract(data).proposals}


def test_a_publishers_embedded_details_are_proposed() -> None:
    found = proposed(make_pdf(["Some article text"], title="x.docx", xmp=XMP_ARTICLE))
    assert found == {
        "title": ("Groundwater lead in Kabwe & Makululu", XMP),
        "publication_type": ("journal_article", XMP),
        "authors": (["Alice Mwansa", "Chileshe Banda"], XMP),
        "year": (2025, XMP),
        "doi": ("10.2166/wh.2025.343", XMP),
        "journal": ("Journal of Water and Health", XMP),
        "volume": ("47", XMP),
        "issue": ("2", XMP),
        "pages": ("101-115", XMP),
    }


def test_the_first_page_gives_a_doi_and_year_when_the_properties_are_junk() -> None:
    data = make_pdf(
        [
            "Medical Journal of Zambia, Vol. 47",
            "Received: 2 January 2021  Published online: 3 March 2021",
            "https://doi.org/10.1080/0376835X.2020.1870934.",
        ],
        title="Microsoft Word - draft3.docx",
        author="anonymous",
    )
    assert proposed(data) == {
        "year": (2021, FIRST_PAGES),
        "doi": ("10.1080/0376835x.2020.1870934", FIRST_PAGES),
    }


@pytest.mark.parametrize(
    ("author", "names"),
    [
        ("Banda, Chileshe; Mwansa, Alice", ["Banda, Chileshe", "Mwansa, Alice"]),
        ("Alice Mwansa and Bob Smith", ["Alice Mwansa", "Bob Smith"]),
        (
            "Alice Mwansa, Bob Smith, Chileshe Banda",
            ["Alice Mwansa", "Bob Smith", "Chileshe Banda"],
        ),
        ("Mwansa, A.", ["Mwansa, A."]),  # one name, its comma kept
        ("Administrator", []),
        ("user123", []),
        ("jdoe@unza.zm", []),
    ],
)
def test_the_author_property_is_split_into_names(author: str, names: list[str]) -> None:
    found = proposed(make_pdf(["text"], title="A real article title", author=author))
    assert found.get("authors", ([], None))[0] == names
    assert found["title"] == ("A real article title", PROPERTIES)


def test_a_pdf_with_nothing_useful_proposes_nothing() -> None:
    details = extract(make_pdf(["Just some words."], pages=3))
    assert details.pages == 3
    assert details.proposals == []


@pytest.mark.parametrize(
    ("data", "message"),
    [
        (b"", "empty"),
        (b"PK\x03\x04 a zip, not a PDF", "not a PDF"),
        (b"%PDF-1.7\nthis is not really a pdf", "could not be read"),
        (b"%PDF-" + b"0" * MAX_PDF_BYTES, "20 MB"),
    ],
)
def test_files_that_are_not_readable_pdfs_are_refused(data: bytes, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        extract(data)


def test_a_password_protected_pdf_is_refused_with_a_reason() -> None:
    with pytest.raises(ValueError, match="password"):
        extract(make_pdf(["https://doi.org/10.1000/x"], password="secret"))


# --- the service and the API ------------------------------------------------------------------


def person(name: str, role: Role = Role.MEMBER) -> Principal:
    return Principal(user_id=name, email=f"{name}@unza.ac.zm", role=role)


ADMIN, AUTHOR = person("admin", Role.ADMIN), person("author")


@pytest.fixture
def service(tmp_path: Path) -> ReportingService:
    service = ReportingService(
        store_backends.reporting_store(tmp_path / "store"), lambda: [SCHOOL, CHEM], lambda _: True
    )
    service.assign(ADMIN, Assignment(AUTHOR.user_id, CHEM.unit_id, UnitRole.CONTRIBUTOR))
    return service


def test_only_staff_who_report_may_read_a_pdf_and_nothing_is_kept(
    service, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.chdir(work)
    data = make_pdf(xmp=XMP_ARTICLE)
    audited = len(service.audit(ADMIN))
    assert service.pdf_details(AUTHOR, data).proposals
    for outsider in (person("outsider"), ADMIN):
        with pytest.raises(PermissionDeniedError):
            service.pdf_details(outsider, data)
    with pytest.raises(InvalidRequestError) as refused:
        service.pdf_details(AUTHOR, b"not a pdf")
    assert refused.value.reason == "pdf_unreadable"
    assert list(work.iterdir()) == []  # nothing written where the API runs
    assert len(service.audit(ADMIN)) == audited  # and nothing recorded: no entry, no event
    assert service.entries(AUTHOR) == []


@pytest.fixture
def api(tmp_path: Path, service: ReportingService):
    h = make_harness(tmp_path)
    admin_token = h.sign_in_by_email(STAFF_ADMIN).access_token
    staff_token = h.sign_in_by_email(STAFF_EMAIL).access_token
    app = create_app(
        lambda: tmp_path / "missing.duckdb",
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


def test_pdf_details_over_the_api(api) -> None:
    anonymous, admin, staff, staff_principal = api
    path = "/api/reporting/pdf-details"
    pdf = make_pdf(xmp=XMP_ARTICLE)
    headers = {"Content-Type": "application/pdf"}
    assert anonymous.post(path, content=pdf, headers=headers).status_code == 401
    assert staff.post(path, content=pdf, headers=headers).status_code == 403  # no department
    grant = {"user_id": staff_principal.user_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    assert admin.post("/api/reporting/assignments", json=grant).status_code == 204
    found = staff.post(path, content=pdf, headers=headers)
    assert found.status_code == 200
    body = found.json()
    assert body["pages"] == 1
    assert {"field": "doi", "value": "10.2166/wh.2025.343", "source": XMP} in body["proposals"]
    refused = staff.post(path, content=b"hello", headers=headers)
    assert refused.status_code == 400 and "not a PDF" in refused.json()["detail"]
    big = staff.post(path, content=b"%PDF-" + b"0" * MAX_PDF_BYTES, headers=headers)
    assert big.status_code == 400 and "20 MB" in big.json()["detail"]


def test_pdf_reading_is_rate_limited(api) -> None:
    _, admin, staff, staff_principal = api
    grant = {"user_id": staff_principal.user_id, "unit_id": CHEM.unit_id, "role": "contributor"}
    admin.post("/api/reporting/assignments", json=grant)
    codes = [
        staff.post("/api/reporting/pdf-details", content=b"%PDF-1.7 x").status_code
        for _ in range(11)
    ]
    assert codes[:10] == [400] * 10 and codes[10] == 429
