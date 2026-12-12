"""Build the private student database: ``python -m ihub.students`` (ADR-022).

1. Reads every SIS Excel extract in ``IHUB_SIS_EXPORT_DIR`` (``data/private/sis/``) with the
   ``unza_sis`` connector and stores the rows unchanged in ``raw_unza_sis.records``.
2. Runs dbt against the ``students`` target, which builds staging, de-duplication and
   ``marts.fact_student_enrolment`` in ``IHUB_STUDENTS_DUCKDB_PATH``
   (``data/private/students.duckdb``).

Both paths are git-ignored. Nothing here touches the public research database. Run it from
the repository root; ``--skip-dbt`` loads the raw rows only.
"""

from __future__ import annotations

import argparse
import logging
import os
import subprocess
import sys
from collections.abc import Sequence
from pathlib import Path

from ihub.connectors.unza_sis import UnzaSisConnector
from ihub.ingest.raw import write_raw
from ihub.settings import get_settings

TRANSFORM = Path(__file__).resolve().parents[3] / "transform"
SEEDS = ("sis_school_codes", "unza_org_units")


def load(folder: Path, db_path: Path) -> int:
    """Load every extract in ``folder`` into ``db_path``; returns the number of rows."""
    return write_raw(db_path, "raw_unza_sis", UnzaSisConnector(folder=folder).fetch())


def build(db_path: Path) -> bool:
    """Build the student models into ``db_path`` with dbt; True when every step passed.

    dbt runs in its own process, so its connection to the database is closed when it ends.
    """
    env = {**os.environ, "IHUB_STUDENTS_DUCKDB_PATH": str(db_path.resolve())}
    dbt = Path(sys.executable).with_name("dbt")
    args = [
        str(dbt) if dbt.exists() else "dbt",
        "--no-send-anonymous-usage-stats",
        "build",
        "--project-dir", str(TRANSFORM),
        "--profiles-dir", str(TRANSFORM),
        "--target", "students",
        "--vars", "{students: true}",
        "--select", "tag:students", *SEEDS,
        # Only tests whose every parent is selected: the research seed tests need tables
        # the student database does not have.
        "--indirect-selection", "cautious",
    ]  # fmt: skip
    return subprocess.run(args, env=env, check=False).returncode == 0


def main(argv: Sequence[str] | None = None) -> int:
    """Load and build; returns the process exit code."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skip-dbt", action="store_true", help="load the raw rows only")
    options = parser.parse_args(argv)
    settings = get_settings()
    rows = load(settings.ihub_sis_export_dir, settings.ihub_students_duckdb_path)
    logging.info("Loaded %d SIS rows into %s.", rows, settings.ihub_students_duckdb_path)
    if rows == 0 or options.skip_dbt:
        return 0 if rows else 1
    return 0 if build(settings.ihub_students_duckdb_path) else 1


if __name__ == "__main__":
    raise SystemExit(main())
