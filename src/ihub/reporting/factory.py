"""Builds the reporting service from the settings (the composition root)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ihub.auth.service import AuthService
from ihub.mart import org_units
from ihub.reporting.models import Unit
from ihub.reporting.service import ReportingService, UnitDirectory
from ihub.reporting.sqlite_store import SqliteReportingStore
from ihub.settings import Settings


def mart_units(database_path: Callable[[], Path], school_name: str) -> UnitDirectory:
    """The reporting school and its departments, as the research mart names them."""

    def units() -> list[Unit]:
        rows = org_units.school_and_departments(database_path(), school_name)
        school_id = next((org_id for org_id, _, kind in rows if kind == "school"), None)
        if school_id is None:
            return []
        return [Unit(org_id, name, kind, school_id) for org_id, name, kind in rows]

    return units


def build_reporting_service(
    settings: Settings,
    database_path: Callable[[], Path],
    auth_service: Callable[[], AuthService],
) -> ReportingService | None:
    """The service, or None when reporting is switched off (the default)."""
    if not settings.ihub_reporting_enabled:
        return None

    def user_exists(user_id: str) -> bool:
        return any(user.user_id == user_id for user in auth_service().list_users())

    return ReportingService(
        SqliteReportingStore(settings.ihub_reporting_db_path),
        mart_units(database_path, settings.ihub_reporting_school),
        user_exists,
    )
