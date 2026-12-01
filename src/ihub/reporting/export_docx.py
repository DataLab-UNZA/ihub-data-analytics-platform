"""Writes a quarterly report as a Word document (ADR-020)."""

from __future__ import annotations

import io

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt

from ihub.reporting.report import NONE, Part, Report, clean

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def _landscape(document: Document) -> None:
    page = document.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    page.page_width, page.page_height = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(page, side, Cm(1.5))
    document.styles["Normal"].font.size = Pt(10)


def _cover(document: Document, report: Report) -> None:
    for text in (
        "THE UNIVERSITY OF ZAMBIA",
        "DIRECTORATE OF RESEARCH AND DEVELOPMENT",
        "RESEARCH PROGRESS REPORT",
    ):
        line = document.add_paragraph()
        line.alignment = WD_ALIGN_PARAGRAPH.CENTER
        line.add_run(text).bold = True
    for label, value in (
        ("School", report.school),
        ("Period of report", report.period),
        ("Covers", report.scope),
        ("Prepared on", report.prepared_on.strftime("%d %B %Y").lstrip("0")),
    ):
        line = document.add_paragraph()
        line.add_run(f"{label}: ").bold = True
        line.add_run(clean(value))
    document.add_paragraph(report.caveat).italic = True
    for who in ("Assistant Dean (Research)", "Head of School"):
        document.add_paragraph(f"{who}: ______________________   Signature: ______________")


def _part(document: Document, part: Part) -> None:
    document.add_heading(part.title, level=1)
    if part.table:
        if part.table.rows:
            table = document.add_table(rows=1, cols=len(part.table.header))
            table.style = "Light Grid Accent 1"
            for cell, text in zip(table.rows[0].cells, part.table.header, strict=True):
                cell.text = text
            table.rows[0]._tr.get_or_add_trPr().append(_repeat_as_header())
            for row in part.table.rows:
                for cell, text in zip(table.add_row().cells, row, strict=True):
                    cell.text = clean(text)
            for row in table.rows:
                for cell in row.cells:
                    for paragraph in cell.paragraphs:
                        for run in paragraph.runs:
                            run.font.size = Pt(8)
        else:
            document.add_paragraph(NONE)
    for department, lines in part.lists:
        document.add_heading(clean(department), level=2)
        if lines == [NONE]:
            document.add_paragraph(NONE)
            continue
        for line in lines:
            document.add_paragraph(clean(line), style="List Bullet")
    if part.note:
        document.add_paragraph(part.note).italic = True


def _repeat_as_header():
    """Mark a table's first row to be repeated on every page it runs onto."""
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    element = OxmlElement("w:tblHeader")
    element.set(qn("w:val"), "true")
    return element


def to_docx(report: Report) -> bytes:
    document = Document()
    _landscape(document)
    document.core_properties.title = f"Research progress report, {report.period}"
    document.core_properties.author = "iHub Analytics"
    _cover(document, report)
    for part in report.parts:
        _part(document, part)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
