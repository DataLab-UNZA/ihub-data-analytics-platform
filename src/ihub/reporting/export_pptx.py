"""Writes the Research Board slides of a quarter as a PowerPoint file (ADR-020).

Long tables and lists run onto further slides, so nothing is cut off.
"""

from __future__ import annotations

import io
from collections.abc import Iterator, Sequence

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.util import Inches, Pt

from ihub.reporting.report import NONE, Part, Report, Table, clean

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ROWS_PER_SLIDE = 9
LINES_PER_SLIDE = 10
MAX_LINE = 220
_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
_BRAND = RGBColor(0x1F, 0x7A, 0x96)
_INK = RGBColor(0x22, 0x22, 0x22)
_TITLE_ONLY, _TITLE_SLIDE = 5, 0  # layouts of the default template


def _chunks[T](items: Sequence[T], size: int) -> Iterator[Sequence[T]]:
    for start in range(0, len(items), size):
        yield items[start : start + size]


def _slide(show: Presentation, title: str):
    slide = show.slides.add_slide(show.slide_layouts[_TITLE_ONLY])
    heading = slide.shapes.title
    heading.left, heading.top = Inches(0.5), Inches(0.3)
    heading.width, heading.height = show.slide_width - Inches(1), Inches(0.9)
    heading.text = title
    heading.text_frame.paragraphs[0].runs[0].font.size = Pt(28)
    heading.text_frame.paragraphs[0].runs[0].font.color.rgb = _BRAND
    return slide


def _table(show: Presentation, title: str, table: Table) -> None:
    rows = table.rows or [(NONE, *[""] * (len(table.header) - 1))]
    for number, chunk in enumerate(_chunks(rows, ROWS_PER_SLIDE)):
        slide = _slide(show, title if number == 0 else f"{title} (continued)")
        grid = slide.shapes.add_table(
            len(chunk) + 1,
            len(table.header),
            Inches(0.5),
            Inches(1.5),
            show.slide_width - Inches(1),
            Inches(0.45) * (len(chunk) + 1),
        ).table
        grid.columns[0].width = Inches(3.2)
        rest = (show.slide_width - Inches(4.2)) // (len(table.header) - 1)
        for column in list(grid.columns)[1:]:
            column.width = rest
        for r, row in enumerate([table.header, *chunk]):
            for c, text in enumerate(row):
                cell = grid.cell(r, c)
                cell.text = clean(text)
                font = cell.text_frame.paragraphs[0].font
                font.size = Pt(13)
                font.color.rgb = _WHITE if r == 0 else _INK
                if r == 0:
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = _BRAND


def _lists(show: Presentation, part: Part) -> None:
    lines = [
        f"{department}: {line}" if len(part.lists) > 1 else line
        for department, found in part.lists
        for line in found
        if line != NONE
    ] or [NONE]
    for number, chunk in enumerate(_chunks(lines, LINES_PER_SLIDE)):
        slide = _slide(show, part.title if number == 0 else f"{part.title} (continued)")
        frame = slide.shapes.add_textbox(
            Inches(0.6), Inches(1.4), show.slide_width - Inches(1.2), Inches(5.6)
        ).text_frame
        frame.word_wrap = True
        for index, line in enumerate(chunk):
            paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
            text = clean(line).replace("\n", " ")
            paragraph.text = f"• {text[:MAX_LINE]}{'…' if len(text) > MAX_LINE else ''}"
            paragraph.font.size = Pt(15)
            paragraph.space_after = Pt(6)


def to_pptx(report: Report) -> bytes:
    show = Presentation()
    show.slide_width, show.slide_height = Inches(13.333), Inches(7.5)
    show.core_properties.title = f"Research progress report, {report.period}"
    show.core_properties.author = "iHub Analytics"
    cover = show.slides.add_slide(show.slide_layouts[_TITLE_SLIDE])
    title, subtitle = cover.shapes.title, cover.placeholders[1]
    for shape, top, height in ((title, 1.6, 1.8), (subtitle, 3.8, 2.6)):
        shape.left, shape.top = Inches(1), Inches(top)
        shape.width, shape.height = show.slide_width - Inches(2), Inches(height)
    title.text = f"Research progress report\n{report.period}"
    subtitle.text = "\n".join(
        [clean(report.school), "Presentation to the Research Board", report.scope, report.caveat]
    )
    for paragraph in subtitle.text_frame.paragraphs:
        paragraph.font.size = Pt(18)
    for part in report.board:
        if part.table:
            _table(show, part.title, part.table)
        else:
            _lists(show, part)
    buffer = io.BytesIO()
    show.save(buffer)
    return buffer.getvalue()
