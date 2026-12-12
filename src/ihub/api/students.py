"""Student dashboard routes (ADR-022): aggregates only, under ``students:read``.

Every route needs ``students:read`` when sign-in is on. Only aggregates are returned, with
small counts suppressed; no route returns a record, an ``AnonId`` or a birth year. Without
an extract the routes answer ``available: false`` (production has none).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query

from ihub.students import analytics
from ihub.students.source import StudentRecords, StudentRecordsProvider

#: A school or level name from the dashboard's filter options ("" for all).
Choice = Annotated[str, Query(max_length=120)]

NOT_AVAILABLE: dict[str, Any] = {
    "available": False,
    "detail": "No student records extract is loaded. Place the anonymised SIS extracts in the"
    " private folder set by IHUB_STUDENT_RECORDS_DIR (ADR-022).",
}


def build_students_router(
    student_records: StudentRecordsProvider, *, read: Sequence[Any] = ()
) -> APIRouter:
    """Create the router; ``read`` guards it when sign-in is on."""
    router = APIRouter(prefix="/api/students", tags=["students"], dependencies=list(read))

    def records() -> StudentRecords | None:
        source = student_records()
        return source.load() if source else None

    @router.get("/dashboard")
    def dashboard(school: Choice = "", level: Choice = "") -> dict[str, Any]:
        """Headline figures, insights, charts and data notes, for one school and level or all."""
        loaded = records()
        if loaded is None:
            return NOT_AVAILABLE
        selection = analytics.Selection(school=school or None, level=level or None)
        return analytics.dashboard(loaded, selection)

    @router.get("/headline")
    def headline() -> dict[str, Any]:
        """The few figures the institutional dashboard shows."""
        loaded = records()
        return NOT_AVAILABLE if loaded is None else analytics.headline(loaded)

    return router
