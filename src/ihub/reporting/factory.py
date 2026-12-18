"""Builds the reporting service from the settings (the composition root)."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from ihub.auth.service import AuthService
from ihub.mart import org_units
from ihub.reporting.matching import MartPublicationIndex
from ihub.reporting.models import Unit
from ihub.reporting.pdf_sandbox import SandboxedPdfExtractor
from ihub.reporting.service import ReportingService, ResearchLookups, UnitDirectory
from ihub.reporting.suggestions import mart_author_finder, mart_publication_finder
from ihub.settings import Settings
from ihub.storage import reporting_store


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

    def name_of(user_id: str) -> str | None:
        user = auth_service().find_user(user_id)
        return (user.name or user.email) if user else None

    return ReportingService(
        reporting_store(settings),
        mart_units(database_path, settings.ihub_reporting_school),
        lambda user_id: auth_service().find_user(user_id) is not None,
        name_of=name_of,
        research=ResearchLookups(
            find_publications=mart_publication_finder(database_path),
            find_authors=mart_author_finder(database_path),
            index=MartPublicationIndex(database_path),
        ),
        read_pdf=SandboxedPdfExtractor(),
    )
