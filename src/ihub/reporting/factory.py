"""Builds the reporting service from the settings (the composition root)."""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from pathlib import Path

from ihub.auth.service import AuthService
from ihub.mart import org_units
from ihub.reporting.models import Unit
from ihub.reporting.service import ReportingService, UnitDirectory
from ihub.reporting.suggestions import mart_publication_finder
from ihub.settings import Settings
from ihub.storage import is_durable, reporting_store

logger = logging.getLogger(__name__)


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
    environ: Mapping[str, str] = os.environ,
) -> ReportingService | None:
    """The service, or None when reporting is switched off (the default).

    Without PostgreSQL it never starts on Cloud Run, even when switched on: the disk there
    is temporary, so submitted records would be lost (ADR-019). Cloud Run sets ``K_SERVICE``
    in every container.
    """
    if not settings.ihub_reporting_enabled:
        return None
    if "K_SERVICE" in environ and not is_durable(settings):
        logger.error(
            "IHUB_REPORTING_ENABLED is set, but quarterly reporting does not start on Cloud "
            "Run: its disk is temporary and records would be lost (ADR-019)."
        )
        return None

    def name_of(user_id: str) -> str | None:
        user = auth_service().find_user(user_id)
        return (user.name or user.email) if user else None

    return ReportingService(
        reporting_store(settings),
        mart_units(database_path, settings.ihub_reporting_school),
        lambda user_id: auth_service().find_user(user_id) is not None,
        name_of=name_of,
        find_publications=mart_publication_finder(database_path),
    )
