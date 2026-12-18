"""Read-only status queries for the app (when the data was last built)."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import duckdb

from ihub.mart._duckdb import MartUnavailableError, connect


def last_pipeline_run(db_path: Path) -> datetime | None:
    """Return the time of the newest pipeline run, or None if there is no data yet."""
    if not db_path.exists():
        return None
    try:
        with connect(db_path) as con:
            row = con.execute("SELECT max(run_at) FROM meta.pipeline_runs").fetchone()
    except (MartUnavailableError, duckdb.Error):
        return None
    return row[0] if row else None
