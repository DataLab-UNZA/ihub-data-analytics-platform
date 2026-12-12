"""Connector for anonymised Student Information System (SIS) extracts (ADR-022).

The SIS has no API the team can reach, so its reports arrive as Excel files. This connector
reads every ``.xlsx`` file in a private, git-ignored folder (``IHUB_SIS_EXPORT_DIR``,
``data/private/sis/`` by default) and yields each data row unchanged, keyed by file and row,
with the column headings as keys. Cleaning and de-duplication happen in dbt.

The records are personal data even though they are anonymised, so they are written only to
the private student database (``ihub.students``), never to the public research database.
"""

from __future__ import annotations

import hashlib
import logging
from collections.abc import Iterator
from datetime import date, datetime
from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from ihub.connectors.base import Connector

logger = logging.getLogger(__name__)


def _cell(value: Any) -> Any:
    """Excel cells as JSON-safe values (dates as ISO text); everything else unchanged."""
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def read_workbook(path: Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield ``(row number, {heading: value})`` for every non-empty row of the first sheet."""
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        rows = workbook.worksheets[0].iter_rows(values_only=True)
        header = next(rows, None)
        if header is None:
            return
        headings = [
            str(h).strip() if h is not None else f"column_{i + 1}" for i, h in enumerate(header)
        ]
        for number, row in enumerate(rows, start=2):
            if all(value is None for value in row):
                continue
            yield (
                number,
                {heading: _cell(value) for heading, value in zip(headings, row, strict=False)},
            )
    finally:
        workbook.close()


class UnzaSisConnector(Connector):
    """Reads anonymised SIS report extracts from a local folder."""

    source_name = "unza_sis"

    def __init__(self, config: dict[str, Any] | None = None, *, folder: Path | None = None) -> None:
        super().__init__(config)
        self.folder = Path(folder or self.config.get("folder") or "data/private/sis")

    def files(self) -> list[Path]:
        """The extracts to load, in name order (temporary Excel lock files are skipped)."""
        if not self.folder.is_dir():
            return []
        return sorted(p for p in self.folder.glob("*.xlsx") if not p.name.startswith("~$"))

    def fetch_records(self) -> Iterator[tuple[str, dict[str, Any]]]:
        files = self.files()
        if not files:
            logger.warning("No SIS extracts (.xlsx) in %s: nothing to load.", self.folder)
        for path in files:
            tag = hashlib.sha256(path.name.encode()).hexdigest()[:12]
            rows = 0
            for number, values in read_workbook(path):
                rows += 1
                yield f"sis:{tag}:{number}", {**values, "_file": path.name, "_row": number}
            logger.info("Read %d rows from %s.", rows, path.name)
