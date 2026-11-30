"""Read-only queries for the units that file quarterly reports (ADR-019)."""

from __future__ import annotations

from pathlib import Path

from ihub.mart._duckdb import fetch


def school_and_departments(db_path: Path, school_name: str) -> list[tuple[str, str, str]]:
    """Return ``(org_id, name, org_type)`` for a school and its departments, school first."""
    rows = fetch(
        db_path,
        """
        SELECT org_id, org_name, org_type
        FROM marts.dim_org
        WHERE org_kind = 'unza_unit' AND school_name = ?
          AND org_type IN ('school', 'department')
        ORDER BY org_type <> 'school', org_name
        """,
        [school_name],
    )
    return [(str(org_id), str(name), str(kind)) for org_id, name, kind in rows]
