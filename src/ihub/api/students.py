"""Student routes: totals from the private student mart (ADR-022).

The route needs ``students:read`` when sign-in is on. Without the private student database
(production, for now) it answers ``{"available": false}`` with the reason, so the dashboard can
say what it needs instead of failing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any

from fastapi import APIRouter

from ihub.mart._duckdb import MartUnavailableError
from ihub.mart.students import StudentFilter
from ihub.students.summary import LEVELS, summary

NOT_AVAILABLE = (
    "The student dashboard needs the private student database, built from the anonymised "
    "SIS extracts with `python -m ihub.students` (ADR-022). It is not on this server."
)


def build_students_router(
    students_db: Callable[[], Path], *, read: Sequence[Any] = ()
) -> APIRouter:
    """Create the router; ``read`` holds the ``students:read`` dependency when sign-in is on."""
    router = APIRouter(prefix="/api", dependencies=list(read))

    @router.get("/students/summary")
    def student_summary(school: str = "", level: str = "") -> dict[str, Any]:
        """Totals for the student dashboard, for one school and level (or all)."""
        if level and level not in LEVELS:
            raise ValueError(f"Unknown level {level!r}.")
        db = students_db()
        if not db.exists():
            return {"available": False, "reason": NOT_AVAILABLE}
        try:
            return summary(db, StudentFilter(school=school, level=level))
        except MartUnavailableError:
            return {"available": False, "reason": NOT_AVAILABLE}

    return router
