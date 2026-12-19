"""Writes a quarterly report as an Excel workbook (ADR-021).

A "Summary" sheet holds the dashboard, section by section, with each chart beside its table;
then each part of the form has a sheet of its own ("Part A", "Part B" …). Whole numbers are
written as numbers; everything else as text, never as a formula, so typed text such as
"=HYPERLINK(…)" stays text.
"""

from __future__ import annotations

import io
import re

from openpyxl import Workbook
from openpyxl.drawing.image import Image
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from ihub.reporting import letterhead
from ihub.reporting.charts import render_all
from ihub.reporting.report import NONE, Part, Report, clean

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
CHART_PIXELS = (560, 315)
CHART_ROWS = 17  # rows the chart covers at the default row height
_WHOLE = re.compile(r"\d{1,15}")
_BOLD = Font(bold=True)
_TITLE = Font(bold=True, size=13)
_HEAD = Font(bold=True, color="FFFFFF")
_HEAD_FILL = PatternFill("solid", fgColor="1F7A96")
_WRAP = Alignment(wrap_text=True, vertical="top")


def _put(sheet: Worksheet, row: int, column: int, value: object, font: Font | None = None):
    text = clean(value)
    cell = sheet.cell(row=row, column=column)
    if _WHOLE.fullmatch(text):
        cell.value = int(text)
    else:
        cell.value = text
        cell.data_type = "s"  # never a formula
    cell.alignment = _WRAP
    if font:
        cell.font = font
    return cell


def _header(sheet: Worksheet, row: int, header: tuple[str, ...]) -> None:
    for column, text in enumerate(header, start=1):
        _put(sheet, row, column, text, _HEAD).fill = _HEAD_FILL


def _write(sheet: Worksheet, row: int, part: Part, images: dict[str, bytes]) -> int:
    """Writes ``part`` from ``row``; returns the first free row after it."""
    start = row
    _put(sheet, row, 1, part.title, _TITLE)
    row += 1
    width = 2
    if part.table:
        width = len(part.table.header)
        _header(sheet, row, part.table.header)
        row += 1
        for values in part.table.rows or [(NONE,)]:
            for column, text in enumerate(values, start=1):
                _put(sheet, row, column, text)
            row += 1
    if part.lists:
        _header(sheet, row, ("Department", "Item"))
        row += 1
        for department, lines in part.lists:
            for line in lines:
                _put(sheet, row, 1, department)
                _put(sheet, row, 2, line)
                row += 1
    if part.note:
        _put(sheet, row, 1, part.note).font = Font(italic=True)
        row += 1
    if part.chart:
        image = Image(io.BytesIO(images[part.chart.key]))
        image.width, image.height = CHART_PIXELS
        sheet.add_image(image, f"{get_column_letter(width + 2)}{start}")
        row = max(row, start + CHART_ROWS)
    return row + 1


def _widths(sheet: Worksheet) -> None:
    for cells in sheet.iter_cols():
        longest = max((len(str(c.value)) for c in cells if c.value is not None), default=8)
        sheet.column_dimensions[cells[0].column_letter].width = min(max(longest, 8), 60) + 2


_UNIVERSITY = Font(name=letterhead.FONT, size=letterhead.SIZE_PT, bold=True)
_CREST_HEIGHT = 80  # pixels


def _letterhead(sheet: Worksheet) -> int:
    """Puts the crest and the university's name at the top; returns the next free row."""
    crest = Image(io.BytesIO(letterhead.crest_png()))
    crest.height, crest.width = _CREST_HEIGHT, round(letterhead.crest_width(_CREST_HEIGHT))
    sheet.add_image(crest, "A1")
    sheet.row_dimensions[1].height = _CREST_HEIGHT * 0.75  # points
    _put(sheet, 2, 1, letterhead.UNIVERSITY, _UNIVERSITY)
    sheet.row_dimensions[2].height = letterhead.SIZE_PT * 1.5
    return 4


def to_xlsx(report: Report) -> bytes:
    images = render_all(report)
    book = Workbook()
    summary = book.worksheets[0]  # a new workbook starts with one worksheet
    if not isinstance(summary, Worksheet):
        raise TypeError("A new workbook should start with a worksheet.")
    summary.title = "Summary"
    row = _letterhead(summary)
    for label, value in (
        ("Research progress report", report.period),
        ("School", report.school),
        ("Covers", report.scope),
        ("Prepared on", report.prepared_on.isoformat()),
    ):
        _put(summary, row, 1, label, _BOLD)
        _put(summary, row, 2, value)
        row += 1
    for text in (report.caveat, report.form_note):
        _put(summary, row, 1, text).font = Font(italic=True)
        row += 1
    row += 1
    for part in report.summary:
        row = _write(summary, row, part, images)
    for part in report.parts:
        sheet = book.create_sheet(part.sheet[:31])
        _write(sheet, 1, part, images)
        sheet.freeze_panes = "A3"
    for sheet in book.worksheets:
        _widths(sheet)
    book.properties.title = f"Research progress report, {report.period}"
    book.properties.creator = "iHub Analytics"
    buffer = io.BytesIO()
    book.save(buffer)
    return buffer.getvalue()
