"""Writes a quarterly report as an editable Word document (ADR-020, ADR-021).

The layout only: what the report says comes from :func:`ihub.reporting.report.build_report`.
"""

from __future__ import annotations

import io

from docx import Document
from docx.document import Document as WordDocument
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt

from ihub.reporting import letterhead
from ihub.reporting.charts import render_all
from ihub.reporting.report import NONE, Part, Report, clean

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
CHART_WIDTH = Cm(16)


def _landscape(document: Document) -> None:
    page = document.sections[0]
    page.orientation = WD_ORIENT.LANDSCAPE
    page.page_width, page.page_height = Cm(29.7), Cm(21.0)
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(page, side, Cm(1.5))
    document.styles["Normal"].font.size = Pt(10)


def _letterhead(document: WordDocument) -> None:
    crest = document.add_paragraph()
    crest.alignment = WD_ALIGN_PARAGRAPH.CENTER
    crest.add_run().add_picture(io.BytesIO(letterhead.crest_png()), height=Cm(2.4))
    heading = document.add_paragraph()
    heading.alignment = WD_ALIGN_PARAGRAPH.CENTER
    run = heading.add_run(letterhead.UNIVERSITY)
    run.bold = True
    run.font.name = letterhead.FONT
    run.font.size = Pt(letterhead.SIZE_PT)


def _cover(document: Document, report: Report) -> None:
    _letterhead(document)
    for text in (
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
    document.add_paragraph().add_run(report.caveat).italic = True
    document.add_paragraph().add_run(report.form_note).italic = True
    for who in ("Assistant Dean (Research)", "Head of School"):
        document.add_paragraph(f"{who}: ______________________   Signature: ______________")


def _repeat_as_header():
    """Mark a table's first row to be repeated on every page it runs onto."""
    element = OxmlElement("w:tblHeader")
    element.set(qn("w:val"), "true")
    return element


def _part(document: Document, part: Part, level: int, images: dict[str, bytes]) -> None:
    document.add_heading(part.title, level=level)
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
        document.add_heading(clean(department), level=level + 1)
        if lines == [NONE]:
            document.add_paragraph(NONE)
            continue
        for line in lines:
            document.add_paragraph(clean(line), style="List Bullet")
    if part.chart:
        document.add_picture(io.BytesIO(images[part.chart.key]), width=CHART_WIDTH)
    if part.note:
        document.add_paragraph().add_run(part.note).italic = True


def to_docx(report: Report) -> bytes:
    images = render_all(report)
    document = Document()
    _landscape(document)
    document.core_properties.title = f"Research progress report, {report.period}"
    document.core_properties.author = "iHub Analytics"
    _cover(document, report)
    document.add_heading("Summary", level=1)
    for part in report.summary:
        _part(document, part, 2, images)
    for part in report.parts:
        _part(document, part, 1, images)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
