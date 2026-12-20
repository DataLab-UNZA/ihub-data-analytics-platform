"""The FastAPI application: error handling, the research routes in :mod:`ihub.api.routes`,
and the authentication and administration routes in :mod:`ihub.auth.api` (ADR-010).
"""

from __future__ import annotations

import logging
import threading
from collections.abc import Callable
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse

from ihub.api.explore_routes import build_explore_router
from ihub.api.learning import build_learning_router
from ihub.api.members import build_members_router
from ihub.api.routes import build_router
from ihub.api.students import build_students_router
from ihub.api.units import UnitScope
from ihub.auth.api import (
    AuthServiceProvider,
    build_admin_router,
    build_auth_router,
    data_access,
    require,
)
from ihub.auth.errors import AuthError
from ihub.auth.factory import build_auth_service
from ihub.auth.rbac import Permission
from ihub.auth.service import AuthService
from ihub.learning import explore as learning_explore
from ihub.learning.explore import LearningTables
from ihub.learning.source import folder_from_settings as learning_folder_from_settings
from ihub.mail.transport import MailDeliveryError
from ihub.mart.research import MartUnavailableError
from ihub.reporting.api import ReportingProvider, build_reporting_router
from ihub.reporting.factory import build_reporting_service
from ihub.reporting.service import DuplicateActivityError, ReportingService
from ihub.security.factory import LazyRateGuard
from ihub.security.policies import EXPORT, QUERY, RateGuardProvider, rate_limit
from ihub.settings import get_settings
from ihub.staff.sources import RosterProvider, choose_roster
from ihub.storage import workspace_store
from ihub.students import explore as student_explore
from ihub.students.explore import StudentTables
from ihub.students.source import StudentRecordsProvider, folder_from_settings
from ihub.workspace.api import WorkspaceProvider, build_workspace_router
from ihub.workspace.service import WorkspaceService

logger = logging.getLogger(__name__)


class LazyAuthService:
    """Builds the auth service on first use and keeps it.

    A failure (for example a missing secret) is not cached, and only the auth routes see
    it, as a 503: the research routes keep working without authentication configured.
    """

    def __init__(self, build: Callable[[], AuthService]) -> None:
        self._build = build
        self._service: AuthService | None = None
        self._lock = threading.Lock()

    def __call__(self) -> AuthService:
        if self._service is None:
            with self._lock:
                if self._service is None:
                    self._service = self._build()
        return self._service


class LazyWorkspaceService:
    """Opens the saved charts and dashboards store on first use."""

    def __init__(self) -> None:
        self._service: WorkspaceService | None = None
        self._lock = threading.Lock()

    def __call__(self) -> WorkspaceService:
        if self._service is None:
            with self._lock:
                if self._service is None:
                    self._service = WorkspaceService(workspace_store(get_settings()))
        return self._service


class LazyReportingService:
    """Builds the reporting service on first use; stays None while reporting is switched off."""

    def __init__(
        self, database_path: Callable[[], Path], auth_service: Callable[[], AuthService]
    ) -> None:
        self._database_path = database_path
        self._auth_service = auth_service
        self._service: ReportingService | None = None
        self._lock = threading.Lock()

    def __call__(self) -> ReportingService | None:
        if self._service is None:
            with self._lock:
                if self._service is None:
                    self._service = build_reporting_service(
                        get_settings(), self._database_path, self._auth_service
                    )
        return self._service


def create_app(
    database_path: Callable[[], Path] | None = None,
    auth_service: AuthServiceProvider | None = None,
    *,
    require_sign_in: bool | None = None,
    workspace_service: WorkspaceProvider | None = None,
    staff_roster: RosterProvider | None = None,
    reporting_service: ReportingProvider | None = None,
    student_records: StudentRecordsProvider | None = None,
    rate_guard: RateGuardProvider | None = None,
) -> FastAPI:
    """Build the app.

    ``database_path`` returns the DuckDB file to read (settings by default);
    ``auth_service`` returns the authentication service (built from settings by default);
    ``require_sign_in`` protects the research routes with RBAC (``IHUB_REQUIRE_SIGN_IN``
    by default, which is on unless set to false);
    ``staff_roster`` returns the roster used for Members and the school credit: by default
    the local CSV at ``IHUB_STAFF_ROSTER_PATH`` when it exists, else the public staff list in
    the database (``marts.dim_staff``, ADR-017), else None;
    ``student_records`` returns the student records source (the private extracts folder at
    ``IHUB_STUDENT_RECORDS_DIR`` by default, ADR-022);
    the Moodle logs come from the private folder at ``IHUB_LEARNING_LOGS_DIR`` (ADR-036); both
    also feed the chart builder (ADR-037);
    ``rate_guard`` returns the guard that applies the app's rate limits (built from settings
    by default, ADR-030).
    """
    if require_sign_in is None:
        require_sign_in = get_settings().ihub_require_sign_in
    app = FastAPI(
        title="iHub research API",
        description="Research metrics from the iHub research mart, and sign-in (ADR-010).",
        version="0.2.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.state.auth_service = auth_service or LazyAuthService(
        lambda: build_auth_service(get_settings())
    )
    app.state.workspace_service = workspace_service or LazyWorkspaceService()
    app.state.rate_guard = rate_guard or LazyRateGuard()
    app.state.reporting_service = reporting_service or LazyReportingService(
        database_path or (lambda: get_settings().ihub_duckdb_path),
        lambda: app.state.auth_service(),
    )

    @app.exception_handler(DuplicateActivityError)
    async def duplicate_activity(_: Request, exc: DuplicateActivityError) -> JSONResponse:
        # The id lets the screen offer "add me to that record".
        return JSONResponse(
            status_code=exc.status_code,
            content={"detail": exc.message, "existing_entry_id": exc.existing_id},
        )

    @app.exception_handler(MartUnavailableError)
    async def mart_unavailable(_: Request, exc: MartUnavailableError) -> JSONResponse:
        return JSONResponse(status_code=503, content={"detail": str(exc)})

    @app.exception_handler(AuthError)
    async def auth_error(_: Request, exc: AuthError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.message}, headers=exc.headers
        )

    @app.exception_handler(MailDeliveryError)
    async def mail_failed(_: Request, exc: MailDeliveryError) -> JSONResponse:
        # The reason (server, port, SMTP code) never contains credentials; showing it lets
        # the person signing in, and the team, see why no code arrived.
        logger.error("Sign-in email not sent: %s", exc)
        return JSONResponse(
            status_code=502, content={"detail": f"We could not send the code email. {exc}"}
        )

    @app.exception_handler(ValueError)
    async def bad_request(_: Request, exc: ValueError) -> JSONResponse:
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    guarded = require_sign_in
    # Exports and queries are limited after the permission check, so a caller without
    # permission gets 401 or 403 rather than using up the session's allowance.
    export_limit = Depends(rate_limit(*EXPORT))
    query_limit = Depends(rate_limit(*QUERY))
    database = database_path or (lambda: get_settings().ihub_duckdb_path)
    students = student_records or folder_from_settings()
    learning = learning_folder_from_settings()
    roster_path = staff_roster or (
        lambda: choose_roster(get_settings().ihub_staff_roster_path, database())
    )
    app.include_router(
        build_router(
            database_path or (lambda: get_settings().ihub_duckdb_path),
            read=[Depends(require(Permission.RESEARCH_READ))] if guarded else [],
            export=[
                *([Depends(require(Permission.RESEARCH_EXPORT))] if guarded else []),
                export_limit,
            ],
            staff_roster=roster_path,
        )
    )
    app.include_router(
        build_members_router(
            database_path or (lambda: get_settings().ihub_duckdb_path),
            roster_path,
            read=[Depends(require(Permission.MEMBERS_READ))] if guarded else [],
        )
    )
    app.include_router(
        build_explore_router(
            database,
            read=[Depends(require(Permission.RESEARCH_READ))] if guarded else [],
            export=[
                *([Depends(require(Permission.RESEARCH_EXPORT))] if guarded else []),
                export_limit,
            ],
            query=[query_limit],
            unit_tables=UnitScope(database, roster_path).chart_tables,
            connectors={
                student_explore.SOURCE: StudentTables(students),
                learning_explore.SOURCE: LearningTables(learning),
            },
            access=data_access if guarded else None,
        )
    )
    app.include_router(
        build_students_router(
            students,
            read=[Depends(require(Permission.STUDENTS_READ))] if guarded else [],
        )
    )
    app.include_router(
        build_learning_router(
            learning,
            read=[Depends(require(Permission.LEARNING_READ))] if guarded else [],
        )
    )
    app.include_router(build_workspace_router())
    app.include_router(build_reporting_router())
    app.include_router(build_auth_router())
    app.include_router(build_admin_router())
    return app


app = create_app()
