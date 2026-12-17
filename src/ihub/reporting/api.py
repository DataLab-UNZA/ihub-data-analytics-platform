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
    model_config = ConfigDict(extra="forbid")


class EntryIn(_Body):
    year: int = Field(ge=2020, le=2100)
    quarter: int = Field(ge=1, le=4)
    department_id: str = Field(max_length=200)
    kind: EntryKind
    data: dict[str, Any]


class EntryPatch(_Body):
    version: int = Field(ge=1)
    data: dict[str, Any]


class VersionIn(_Body):
    version: int = Field(ge=1)


class ReviewIn(_Body):
    version: int = Field(ge=1)
    decision: Literal["approve", "return"]
    note: str = Field(default="", max_length=2000)


class CopyIn(_Body):
    year: int = Field(ge=2020, le=2100)
    quarter: int = Field(ge=1, le=4)
    department_id: str = Field(max_length=200)
    kind: EntryKind


class AssignmentIn(_Body):
    user_id: str = Field(min_length=1, max_length=200)
    unit_id: str = Field(min_length=1, max_length=200)
    role: UnitRole


class PeriodIn(_Body):
    school_id: str = Field(max_length=200)
    status: PeriodStatus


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
    router = APIRouter(prefix="/api/reporting", tags=["reporting"])
    limiter = RateLimiter()

    def within_limit(principal: Reader) -> None:
        limiter.check(principal.user_id)

    limited = [Depends(within_limit)]  # on every route that changes data
    exports = RateLimiter(limit=10)  # building documents is the costliest thing here

    def within_export_limit(principal: Reader) -> None:
        exports.check(principal.user_id)

    media_types = {
        "docx": export_docx.MEDIA_TYPE,
        "pdf": export_pdf.MEDIA_TYPE,
        "xlsx": export_xlsx.MEDIA_TYPE,
        "pptx": export_pptx.MEDIA_TYPE,
    }

    @router.get("/export", dependencies=[Depends(within_export_limit)])
    def export(
        principal: Reader,
        service: Reporting,
        year: Year,
        quarter: Quarter,
        format_: Annotated[Literal["docx", "pdf", "xlsx", "pptx"], Query(alias="format")],
        department_id: Annotated[str | None, Query(max_length=200)] = None,
    ) -> Response:
        """The quarter's report as a file, from approved records the person may see."""
        content = service.export(principal, Period(year, quarter), format_, department_id or None)
        name = f"research-report-{year}-Q{quarter}.{format_}"
        return Response(
            content,
            media_type=media_types[format_],
            headers={
                "Content-Disposition": f'attachment; filename="{name}"',
                "Cache-Control": "no-store",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @router.get("/suggestions")
    def suggestions(
        principal: Reader,
        service: Reporting,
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

    pdf_reads = RateLimiter(limit=10)  # reading a PDF is costly; ten a minute is plenty

    def within_pdf_limit(principal: Reader) -> None:
        pdf_reads.check(principal.user_id)

    @router.post("/pdf-details", dependencies=[Depends(within_pdf_limit)])
    async def pdf_details(
        request: Request, principal: Reader, service: Reporting
    ) -> dict[str, Any]:
        """Details read from a publication's PDF, sent as the raw request body, for staff to
        review before applying (ADR-027). The file is read in memory and never kept.
        """
        too_large = InvalidRequestError("The PDF must be 20 MB or smaller.", reason="too_large")
        if int(request.headers.get("content-length") or 0) > MAX_PDF_BYTES:
            raise too_large
        chunks, size = [], 0
        async for chunk in request.stream():
            size += len(chunk)
            if size > MAX_PDF_BYTES:
                raise too_large
            chunks.append(chunk)
        details = await run_in_threadpool(service.pdf_details, principal, b"".join(chunks))
        return {"pages": details.pages, "proposals": [asdict(p) for p in details.proposals]}

    @router.get("/matches")
    def matches(
        principal: Reader,
        service: Reporting,
        year: Year,
        quarter: Quarter,
        department_id: Annotated[str, Query(max_length=200)],
        title: Annotated[str, Query(max_length=500)] = "",
        doi: Annotated[str, Query(max_length=200)] = "",
        publication_year: Annotated[int | None, Query(ge=1900, le=2100)] = None,
        first_author: Annotated[str, Query(max_length=300)] = "",
        editing: Annotated[str | None, Query(max_length=100)] = None,
    ) -> dict[str, Any]:
        """Publications in the harvested research data that may be the one being entered, and
        records of this quarter that may already report it (ADR-026). Nothing is fetched.
        """
        query = MatchQuery(
            doi=normalise_doi(doi),
            title=title,
            year=publication_year,
            first_author=first_author,
        )
        result, existing, duplicates = service.matches(
            principal,
            period=Period(year, quarter),
            department_id=department_id,
            query=query,
            editing=editing,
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

    @router.get("/entries")
    def entries(
        principal: Reader,
        service: Reporting,
        year: Annotated[int | None, Query(ge=2020, le=2100)] = None,
        quarter: Annotated[int | None, Query(ge=1, le=4)] = None,
        status_: Annotated[EntryStatus | None, Query(alias="status")] = None,
        department_id: Annotated[str | None, Query(max_length=200)] = None,
        mine: bool = False,
    ) -> list[dict[str, Any]]:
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
    def assignments(principal: Reader, service: Reporting) -> list[dict[str, Any]]:
        return [asdict(a) for a in service.all_assignments(principal)]

    @router.post("/assignments", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited)
    def assign(body: AssignmentIn, principal: Reader, service: Reporting) -> None:
        service.assign(principal, Assignment(body.user_id, body.unit_id, body.role))

    @router.delete("/assignments", status_code=status.HTTP_204_NO_CONTENT, dependencies=limited)
    def unassign(body: AssignmentIn, principal: Reader, service: Reporting) -> None:
        service.unassign(principal, Assignment(body.user_id, body.unit_id, body.role))

    @router.get("/audit")
    def audit(
        principal: Reader,
        service: Reporting,
        entity_id: Annotated[str | None, Query(max_length=300)] = None,
    ) -> list[dict[str, Any]]:
        return [asdict(event) for event in service.audit(principal, entity_id)]

    return router
