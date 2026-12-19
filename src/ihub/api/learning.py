"""Learning dashboard routes (ADR-036): aggregates only, under ``learning:read``.

Every route needs ``learning:read`` when sign-in is on. Only aggregates are returned, with small
counts suppressed; no route returns an event, a hash, a name or an address. Without log
downloads the routes answer ``available: false`` (production has none).
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Annotated, Any

from fastapi import APIRouter, Query

from ihub.learning import analytics
from ihub.learning.source import LearningLogsProvider, LearningRecords

#: A course code from the dashboard's filter options ("" for all).
Choice = Annotated[str, Query(max_length=60)]

NOT_AVAILABLE: dict[str, Any] = {
    "available": False,
    "detail": "No Moodle log downloads are loaded. Place the course log downloads (.csv) in the"
    " private folder set by IHUB_LEARNING_LOGS_DIR (ADR-036).",
}


def build_learning_router(
    learning_logs: LearningLogsProvider, *, read: Sequence[Any] = ()
) -> APIRouter:
    """Create the router; ``read`` guards it when sign-in is on."""
    router = APIRouter(prefix="/api/learning", tags=["learning"], dependencies=list(read))

    def records() -> LearningRecords | None:
        source = learning_logs()
        return source.load() if source else None

    @router.get("/dashboard")
    def dashboard(course: Choice = "") -> dict[str, Any]:
        """Headline figures, insights, charts and data notes, for one course or all."""
        loaded = records()
        if loaded is None:
            return NOT_AVAILABLE
        return analytics.dashboard(loaded, analytics.Selection(course=course or None))

    @router.get("/headline")
    def headline() -> dict[str, Any]:
        """The few figures the institutional dashboard could show."""
        loaded = records()
        return NOT_AVAILABLE if loaded is None else analytics.headline(loaded)

    return router
