"""Routes for quarterly reporting under /api/reporting (ADR-019).

Every route needs a signed-in user; the service decides what that user may see and change.
The person is always taken from the verified token, never from the request. When reporting is
switched off the routes answer 503, so a deployment without durable storage cannot collect data
that it would lose.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query, Request, Response, status
from fastapi.concurrency import run_in_threadpool
from pydantic import BaseModel, ConfigDict, Field

from ihub.auth.api import require
from ihub.auth.errors import AuthError, InvalidRequestError
from ihub.auth.models import Principal
from ihub.auth.rbac import Permission
from ihub.reporting import export_docx, export_pdf, export_pptx, export_xlsx
from ihub.reporting.limits import RateLimiter
from ihub.reporting.matching import MatchQuery
from ihub.reporting.models import (
    Assignment,
    Entry,
    EntryKind,
    EntryStatus,
    Period,
    PeriodStatus,
    ReportingYear,
    UnitRole,
)
from ihub.reporting.payloads import normalise_doi, title_of
from ihub.reporting.pdf_details import MAX_PDF_BYTES
from ihub.reporting.service import ReportingService
from ihub.reporting.summary import summarise


class ReportingOffError(AuthError):
    """Quarterly reporting is not switched on here."""

    status_code = 503

    def __init__(self) -> None:
        super().__init__("Quarterly reporting is not switched on in this deployment.")


ReportingProvider = Callable[[], ReportingService | None]
Reader = Annotated[Principal, Depends(require(Permission.RESEARCH_READ))]
# Reporting administration: declared on the route as well as checked in the service, so the
# route asks for the second step (ADR-031) and documents what it needs (ADR-032).
Manager = Annotated[Principal, Depends(require(Permission.REPORTING_MANAGE))]


def get_reporting(request: Request, _: Reader) -> ReportingService:
    """The service, once the person is known to be signed in."""
    service = request.app.state.reporting_service()
    if service is None:
        raise ReportingOffError
    return service


Reporting = Annotated[ReportingService, Depends(get_reporting)]
Year = Annotated[int, Query(ge=2020, le=2100)]
Quarter = Annotated[int, Query(ge=1, le=4)]


class _Body(BaseModel):
    """A request body that refuses fields it does not know."""

    model_config = ConfigDict(extra="forbid")


class EntryIn(_Body):
    """A new record for a department and quarter."""

    year: int = Field(ge=2020, le=2100)
    quarter: int = Field(ge=1, le=4)
    department_id: str = Field(max_length=200)
    kind: EntryKind
    data: dict[str, Any]


class EntryPatch(_Body):
    """New details for a record, with the version they were based on."""

    version: int = Field(ge=1)
    data: dict[str, Any]


class VersionIn(_Body):
    """The version of a record the change is based on."""

    version: int = Field(ge=1)


class ReviewIn(_Body):
    """An approval or a return, with an optional note."""

    version: int = Field(ge=1)
    decision: Literal["approve", "return"]
    note: str = Field(default="", max_length=2000)


class CopyIn(_Body):
    """Which quarter, department and kind to copy last quarter's records into."""

    year: int = Field(ge=2020, le=2100)
    quarter: int = Field(ge=1, le=4)
    department_id: str = Field(max_length=200)
    kind: EntryKind


class AssignmentIn(_Body):
    """A person's role in a reporting unit."""

    user_id: str = Field(min_length=1, max_length=200)
    unit_id: str = Field(min_length=1, max_length=200)
    role: UnitRole


class PeriodIn(_Body):
    """Open or close a quarter for a school."""

    school_id: str = Field(max_length=200)
    status: PeriodStatus


class MatchParams(BaseModel):
    """What is known so far about the publication being entered."""

    year: int = Field(ge=2020, le=2100)
    quarter: int = Field(ge=1, le=4)
    department_id: str = Field(max_length=200)
    title: str = Field(default="", max_length=500)
    doi: str = Field(default="", max_length=200)
    publication_year: int | None = Field(default=None, ge=1900, le=2100)
    first_author: str = Field(default="", max_length=300)
    editing: str | None = Field(default=None, max_length=100)


def entry_out(entry: Entry, principal: Principal, service: ReportingService) -> dict[str, Any]:
    """An entry as the screens need it. Other people's ids stay on the server."""
    return {
        "author": service.person_name(entry.author_id),
        "entry_id": entry.entry_id,
        "year": entry.period.year,
        "quarter": entry.period.quarter,
        "school_id": entry.school_id,
        "department_id": entry.department_id,
        "kind": entry.kind,
        "status": entry.status,
        "title": title_of(entry.data),
        "data": entry.data,
        "version": entry.version,
        "updated_at": entry.updated_at,
        "submitted_at": entry.submitted_at,
        "review_note": entry.review_note,
        "mine": entry.author_id == principal.user_id,
        "joined": principal.user_id in entry.contributors,
        "contributor_count": len(entry.contributors),
    }


def build_reporting_router() -> APIRouter:
    """Quarterly reporting routes; every route that changes data is rate-limited per person."""
    router = APIRouter(prefix="/api/reporting", tags=["reporting"])
    limiter = RateLimiter()

    def within_limit(principal: Reader) -> None:
        limiter.check(principal.user_id)

    limited = [Depends(within_limit)]  # on every route that changes data
    _add_document_routes(router)
    _add_lookup_routes(router)
    _add_entry_routes(router, limited)
    _add_review_routes(router, limited)
    _add_administration_routes(router, limited)
    return router


MEDIA_TYPES = {
    "docx": export_docx.MEDIA_TYPE,
    "pdf": export_pdf.MEDIA_TYPE,
    "xlsx": export_xlsx.MEDIA_TYPE,
    "pptx": export_pptx.MEDIA_TYPE,
}


async def _read_pdf(request: Request) -> bytes:
    """The uploaded PDF, refused as soon as it is known to be over the size limit."""
    too_large = InvalidRequestError("The PDF must be 20 MB or smaller.", reason="too_large")
    if int(request.headers.get("content-length") or 0) > MAX_PDF_BYTES:
        raise too_large
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_PDF_BYTES:
            raise too_large
        chunks.append(chunk)
    return b"".join(chunks)


def _add_document_routes(router: APIRouter) -> None:
    """Report files and PDF reading: the costly routes, with their own tighter limits."""
    exports = RateLimiter(limit=10)  # building documents is the costliest thing here
    pdf_reads = RateLimiter(limit=10)  # reading a PDF is costly; ten a minute is plenty

    def within_export_limit(principal: Reader) -> None:
        exports.check(principal.user_id)

    def within_pdf_limit(principal: Reader) -> None:
        pdf_reads.check(principal.user_id)

    @router.get("/export", dependencies=[Depends(within_export_limit)])
    def export(
        principal: Reader,
        service: Reporting,
        *,
        year: Year,
        format_: Annotated[Literal["docx", "pdf", "xlsx", "pptx"], Query(alias="format")],
        quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
        department_id: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Response:
        """A quarter's report as a file, or the year's with no quarter (ADR-035).

        Built from the approved records the person may see.
        """
        span = Period(year, quarter) if quarter else ReportingYear(year)
        content = service.export(principal, span, format_, department_id or None)
        name = f"research-report-{span.key}.{format_}"
        return Response(
            content,
            media_type=MEDIA_TYPES[format_],
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.post("/pdf-details", dependencies=[Depends(within_pdf_limit)])
    async def pdf_details(
        request: Request, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        """Details read from a publication's PDF, sent as the raw request body (ADR-027).

        Staff review them before applying. The file is read in memory and never kept.
        """
        data = await _read_pdf(request)
        details = await run_in_threadpool(service.pdf_details, principal, data)
        return {"pages": details.pages, "proposals": [asdict(p) for p in details.proposals]}


def _doi_status(typed: str, doi: str | None, found: bool | None) -> str:
    """What became of the DOI typed, so the form can say so rather than search silently."""
    if doi is None:
        return "invalid" if typed.strip() else "none"
    if found is None:
        return "not_searched"  # the research data could not be read
    return "found" if found else "not_found"


def _add_lookup_routes(router: APIRouter) -> None:
    """Read-only help while entering records, and the dashboard's figures."""

    @router.get("/suggestions")
    def suggestions(
        principal: Reader,
        service: Reporting,
        *,
        year: Year,
        quarter: Quarter,
        department_id: Annotated[str, Query(max_length=200)],
        q: Annotated[str, Query(max_length=200)] = "",
    ) -> list[dict[str, Any]]:
        """Publications from the research data for the person to confirm."""
        found = service.suggestions(
            principal, period=Period(year, quarter), department_id=department_id, search=q
        )
        return [{**asdict(item), "existing_entry_id": existing} for item, existing in found]

    @router.get("/authors")
    def authors(
        principal: Reader,
        service: Reporting,
        q: Annotated[str, Query(max_length=100)] = "",
    ) -> list[dict[str, Any]]:
        """Authors in the research data whose name contains ``q``, suggested while typing."""
        return [asdict(author) for author in service.author_suggestions(principal, q)]

    @router.get("/matches")
    def matches(
        principal: Reader, service: Reporting, params: Annotated[MatchParams, Query()]
    ) -> dict[str, Any]:
        """Publications in the harvested data that may be the one being entered (ADR-026).

        Also lists records of this quarter that may already report it. Nothing is fetched.
        """
        doi = normalise_doi(params.doi)
        query = MatchQuery(
            doi=doi,
            title=params.title,
            year=params.publication_year,
            first_author=params.first_author,
        )
        result, existing, duplicates = service.matches(
            principal,
            period=Period(params.year, params.quarter),
            department_id=params.department_id,
            query=query,
            editing=params.editing,
        )
        return {
            "available": result.available,
            "searched": result.searched,
            "not_searched": result.not_searched,
            "candidates": [
                {**asdict(candidate), "existing_entry_id": existing.get(position)}
                for position, candidate in enumerate(result.candidates)
            ],
            "possible_duplicates": duplicates,
            "doi_status": _doi_status(params.doi, doi, result.doi_found),
        }

    @router.get("/summary")
    def summary(
        principal: Reader,
        service: Reporting,
        year: Year,
        quarter: Quarter,
        department_id: Annotated[str | None, Query(max_length=200)] = None,
    ) -> dict[str, Any]:
        """The dashboard's figures, from approved records the person may see."""
        found = service.quarter(principal, Period(year, quarter), department_id or None)
        return summarise(found)

    @router.get("/me")
    def me(principal: Reader, service: Reporting) -> dict[str, Any]:
        """The units that report, and the signed-in person's roles in them."""
        return {
            "units": [asdict(unit) for unit in service.units()],
            "assignments": [
                {"unit_id": a.unit_id, "role": a.role} for a in service.assignments_of(principal)
            ],
            "can_manage": principal.has(Permission.REPORTING_MANAGE),
            "can_view_figures": service.may_view_figures(principal),
        }


def _add_entry_routes(router: APIRouter, limited: list[Any]) -> None:
    """Listing, creating, changing and deleting records."""

    @router.get("/entries")
    def entries(
        principal: Reader,
        service: Reporting,
        *,
        year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
        quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
        status_: Annotated[EntryStatus | None, Query(alias="status")] = None,
        department_id: Annotated[str | None, Query(max_length=200)] = None,
        mine: bool = False,
    ) -> list[dict[str, Any]]:
        """The records the person may see, optionally of one quarter, status or department."""
        if (year is None) != (quarter is None):
            raise ValueError("Give both the year and the quarter, or neither.")
        period = Period(year, quarter) if year is not None and quarter is not None else None
        found = service.entries(
            principal, period=period, status=status_, department_id=department_id, mine=mine
        )
        return [entry_out(entry, principal, service) for entry in found]

    @router.post("/entries", status_code=status.HTTP_201_CREATED, dependencies=limited)
    def create(body: EntryIn, principal: Reader, service: Reporting) -> dict[str, Any]:
        entry = service.create(
            principal,
            period=Period(body.year, body.quarter),
            department_id=body.department_id,
            kind=body.kind,
            data=body.data,
        )
        return entry_out(entry, principal, service)

    @router.post("/copy-previous", dependencies=limited)
    def copy_previous(body: CopyIn, principal: Reader, service: Reporting) -> dict[str, int]:
        """Copy last quarter's approved staffing return into a draft."""
        copies = service.copy_previous(
            principal,
            period=Period(body.year, body.quarter),
            department_id=body.department_id,
            kind=body.kind,
        )
        return {"copied": len(copies)}

    @router.get("/entries/{entry_id}")
    def entry(entry_id: str, principal: Reader, service: Reporting) -> dict[str, Any]:
        return entry_out(service.entry(principal, entry_id), principal, service)

    @router.patch("/entries/{entry_id}", dependencies=limited)
    def update(
        entry_id: str, body: EntryPatch, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        changed = service.update(principal, entry_id, version=body.version, data=body.data)
        return entry_out(changed, principal, service)

    @router.delete(
        "/entries/{entry_id}", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited
    )
    def delete(
        entry_id: str,
        principal: Reader,
        service: Reporting,
        version: Annotated[int, Query(ge=1)],
    ) -> None:
        service.delete(principal, entry_id, version=version)


def _add_review_routes(router: APIRouter, limited: list[Any]) -> None:
    """Submitting, withdrawing, reviewing and joining records."""

    @router.post("/entries/{entry_id}/submit", dependencies=limited)
    def submit(
        entry_id: str, body: VersionIn, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        return entry_out(
            service.submit(principal, entry_id, version=body.version), principal, service
        )

    @router.post("/entries/{entry_id}/withdraw", dependencies=limited)
    def withdraw(
        entry_id: str, body: VersionIn, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        """Take a record that is waiting for approval back to a draft."""
        withdrawn = service.withdraw(principal, entry_id, version=body.version)
        return entry_out(withdrawn, principal, service)

    @router.post("/entries/{entry_id}/review", dependencies=limited)
    def review(
        entry_id: str, body: ReviewIn, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        reviewed = service.review(
            principal,
            entry_id,
            version=body.version,
            approve=body.decision == "approve",
            note=body.note,
        )
        return entry_out(reviewed, principal, service)

    @router.post("/entries/{entry_id}/contributors", dependencies=limited)
    def join(entry_id: str, principal: Reader, service: Reporting) -> dict[str, Any]:
        """Add yourself to a colleague's record (co-author or co-investigator)."""
        return entry_out(service.join(principal, entry_id), principal, service)


def _add_administration_routes(router: APIRouter, limited: list[Any]) -> None:
    """Quarter status per school, reporting roles and the audit log."""

    @router.get("/periods/{year}/{quarter}")
    def period(
        year: int,
        quarter: int,
        school_id: Annotated[str, Query(max_length=200)],
        service: Reporting,
    ) -> dict[str, Any]:
        found = service.period_status(Period(year, quarter), school_id)
        return {"year": year, "quarter": quarter, "school_id": school_id, "status": found}

    @router.put(
        "/periods/{year}/{quarter}", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited
    )
    def set_period(
        year: int, quarter: int, body: PeriodIn, principal: Reader, service: Reporting
    ) -> None:
        service.set_period_status(principal, Period(year, quarter), body.school_id, body.status)

    @router.get("/assignments")
    def assignments(principal: Manager, service: Reporting) -> list[dict[str, Any]]:
        return [asdict(a) for a in service.all_assignments(principal)]

    @router.post("/assignments", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited)
    def assign(body: AssignmentIn, principal: Manager, service: Reporting) -> None:
        service.assign(principal, Assignment(body.user_id, body.unit_id, body.role))

    @router.delete("/assignments", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited)
    def unassign(body: AssignmentIn, principal: Manager, service: Reporting) -> None:
        service.unassign(principal, Assignment(body.user_id, body.unit_id, body.role))

    @router.get("/audit")
    def audit(
        principal: Manager,
        service: Reporting,
        entity_id: Annotated[str | None, Query(max_length=300)] = None,
    ) -> list[dict[str, Any]]:
        return [asdict(event) for event in service.audit(principal, entity_id)]
