"""Writes a quarterly report as a read-only PDF (ADR-021).

The same sections, in the same order, as the Word report. The file opens without a password
but carries the "no editing" permission; readers honour it, though it is not protection.
Typed text is escaped, so it is never read as markup.
"""

from __future__ import annotations

import io
import secrets
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.pdfencrypt import StandardEncryption
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import (
    Image,
    KeepTogether,
    ListFlowable,
    ListItem,
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

from ihub.reporting import letterhead
from ihub.reporting.charts import render_all
from ihub.reporting.report import NONE, Part, Report, clean

MEDIA_TYPE = "application/pdf"
PAGE = landscape(A4)
MARGIN = 1.5 * cm
CHART_WIDTH = 16 * cm
_BRAND = colors.HexColor("#1F7A96")
_STYLES = getSampleStyleSheet()
_CELL = _STYLES["BodyText"].clone("Cell", fontSize=7.5, leading=9)
_HEAD = _CELL.clone("Head", textColor=colors.white, fontName="Helvetica-Bold")
_NOTE = _STYLES["BodyText"].clone("Note", fontName="Helvetica-Oblique")
_UNIVERSITY = _STYLES["Title"].clone(
    "University",
    fontName=letterhead.PDF_FONT,
    fontSize=letterhead.SIZE_PT,
    leading=letterhead.SIZE_PT * 1.25,
    alignment=TA_CENTER,
)
_CREST_HEIGHT = 2.4 * cm


def _text(value: object, style=None) -> Paragraph:
    lines = escape(clean(value)).replace("\n", "<br/>")
    return Paragraph(lines, style or _STYLES["BodyText"])


def _table(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> Table:
    width = (PAGE[0] - 2 * MARGIN) / len(header)
    grid = Table(
        [[_text(h, _HEAD) for h in header], *[[_text(c, _CELL) for c in row] for row in rows]],
        colWidths=[width] * len(header),
        repeatRows=1,
    )
    grid.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), _BRAND),
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#BBBBBB")),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ]
        )
    )
    return grid


def _chart(png: bytes) -> Image:
    image = Image(io.BytesIO(png))
    scale = CHART_WIDTH / image.imageWidth
    image.drawWidth, image.drawHeight = CHART_WIDTH, image.imageHeight * scale
    return image


def _part(part: Part, heading: str, images: dict[str, bytes]) -> list:
    story: list = [_text(part.title, _STYLES[heading])]
    if part.table:
        story.append(_table(part.table.header, part.table.rows) if part.table.rows else _text(NONE))
    for department, lines in part.lists:
        story.append(_text(department, _STYLES["Heading4"]))
        if lines == [NONE]:
            story.append(_text(NONE))
        else:
            story.append(
                ListFlowable(
                    [ListItem(_text(line), leftIndent=12) for line in lines], bulletType="bullet"
                )
            )
    if part.chart:
        story.append(KeepTogether([Spacer(1, 6), _chart(images[part.chart.key])]))
    if part.note:
        story.append(_text(part.note, _NOTE))
    story.append(Spacer(1, 10))
    return story


def to_pdf(report: Report) -> bytes:
    images = render_all(report)
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=PAGE,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=f"Research progress report, {report.period}",
        author="iHub Analytics",
        encrypt=StandardEncryption(
            "",  # opens without a password
            ownerPassword=secrets.token_hex(16),
            canPrint=1,
            canCopy=1,
            canModify=0,
            canAnnotate=0,
            strength=128,
        ),
    )
    story: list = [
        Image(
            io.BytesIO(letterhead.crest_png()),
            width=letterhead.crest_width(_CREST_HEIGHT),
            height=_CREST_HEIGHT,
        ),
        _text(letterhead.UNIVERSITY, _UNIVERSITY),
        _text("Directorate of Research and Development", _STYLES["Heading2"]),
        _text("Research progress report", _STYLES["Heading2"]),
    ]
    for label, value in (
        ("School", report.school),
        ("Period of report", report.period),
        ("Covers", report.scope),
        ("Prepared on", report.prepared_on.strftime("%d %B %Y").lstrip("0")),
    ):
        story.append(Paragraph(f"<b>{label}:</b> {escape(clean(value))}", _STYLES["BodyText"]))
    story += [_text(report.caveat, _NOTE), _text(report.form_note, _NOTE), PageBreak()]
    story.append(_text("Summary", _STYLES["Heading1"]))
    for part in report.summary:
        story += _part(part, "Heading2", images)
    story.append(PageBreak())
    for part in report.parts:
        story += _part(part, "Heading1", images)
    document.build(story)
    return buffer.getvalue()
