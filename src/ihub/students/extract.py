"""Reading SIS registration report workbooks as they are (ADR-022): the raw step.

Nothing here cleans a value; that is :mod:`ihub.students.records`. A workbook without the
expected columns is reported as skipped, so one bad file does not hide the others.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from zipfile import BadZipFile

from openpyxl import load_workbook
from openpyxl.utils.exceptions import InvalidFileException

#: The columns every extract must have (the SIS "registration report" layout).
REQUIRED_COLUMNS: tuple[str, ...] = (
    "AnonId",
    "BirthYear",
    "Gender",
    "Academic Year",
    "Year Of Study",
    "School",
    "Program",
    "Status",
    "Sponsor",
    "Nationality",
)

#: Columns read when present.
OPTIONAL_COLUMNS: tuple[str, ...] = (
    "MajorDescription",
    "MinorDescription",
    "Comment",
    "Category",
    "Mode",
)


@dataclass(frozen=True)
class RawRow:
    """One spreadsheet row, keyed by column name, with the file it came from."""

    file: str
    file_order: int
    values: dict[str, object]


@dataclass
class Extract:
    """Every row read from a folder of workbooks, and the files that could not be read."""

    rows: list[RawRow] = field(default_factory=list)
    files: list[str] = field(default_factory=list)
    skipped: list[str] = field(default_factory=list)


def _header(cells: tuple[object, ...]) -> list[str]:
    return [" ".join(str(cell).split()) if cell is not None else "" for cell in cells]


def read_workbook(path: Path, file_order: int = 0) -> list[RawRow]:
    """Return the non-empty rows of the first sheet of ``path``.

    Raises ValueError naming the missing columns when the sheet is not an SIS extract.
    """
    workbook = load_workbook(path, read_only=True, data_only=True)
    try:
        sheet = workbook.worksheets[0]
        rows = sheet.iter_rows(values_only=True)
        header = _header(next(rows, ()))
        missing = [name for name in REQUIRED_COLUMNS if name not in header]
        if missing:
            raise ValueError(f"{path.name} is missing the columns {', '.join(missing)}")
        wanted = [name for name in (*REQUIRED_COLUMNS, *OPTIONAL_COLUMNS) if name in header]
        index = {name: header.index(name) for name in wanted}
        out = []
        for cells in rows:
            if not cells or all(cell is None or str(cell).strip() == "" for cell in cells):
                continue
            values = {name: cells[i] if i < len(cells) else None for name, i in index.items()}
            out.append(RawRow(file=path.name, file_order=file_order, values=values))
        return out
    finally:
        workbook.close()


def read_folder(folder: Path) -> Extract:
    """Read every ``.xlsx`` file in ``folder``, in name order (later files win ties)."""
    extract = Extract()
    folder = Path(folder)
    if not folder.is_dir():
        return extract
    paths = sorted(p for p in folder.glob("*.xlsx") if not p.name.startswith("~$"))
    for order, path in enumerate(paths):
        try:
            extract.rows.extend(read_workbook(path, order))
            extract.files.append(path.name)
        except (ValueError, OSError, KeyError, BadZipFile, InvalidFileException) as exc:
            # The reason names columns or the file, never a value from a row.
            extract.skipped.append(str(exc) if isinstance(exc, ValueError) else path.name)
    return extract
