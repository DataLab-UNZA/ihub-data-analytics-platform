"""Writes a quarter's presentation to the Research Board as a PowerPoint file (ADR-020, ADR-021).

Laid out as the Assistant Dean (Research) presents it: a title slide, an outline, the key
figures, then each section (its chart, then its table), the challenges, the way forward and a
closing slide. Long tables and lists run onto further slides, so nothing is cut off.
"""

from __future__ import annotations

import io
from collections.abc import Iterator, Sequence

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import PP_ALIGN
from pptx.slide import Slide
from pptx.util import Emu, Inches, Length, Pt

from ihub.reporting import letterhead
from ihub.reporting.charts import render_all
from ihub.reporting.report import NONE, Part, Report, Table, clean

MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
ROWS_PER_SLIDE = 9
LINES_PER_SLIDE = 10
MAX_LINE = 220
KEY_FIGURES = "Key figures"
CLOSING = "Thank you"
_WHITE = RGBColor(0xFF, 0xFF, 0xFF)
_BRAND = RGBColor(0x1F, 0x7A, 0x96)
_INK = RGBColor(0x22, 0x22, 0x22)
_MUTED = RGBColor(0x66, 0x66, 0x66)
_TILE = RGBColor(0xEE, 0xF5, 0xF8)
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


def _textbox(slide, left, top, width, height, lines: Sequence[str], size: int = 15):
    frame = slide.shapes.add_textbox(left, top, width, height).text_frame
    frame.word_wrap = True
    for index, line in enumerate(lines):
        paragraph = frame.paragraphs[0] if index == 0 else frame.add_paragraph()
        paragraph.text = line
        paragraph.font.size = Pt(size)
        paragraph.space_after = Pt(6)
    return frame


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
        bullets = []
        for line in chunk:
            text = clean(line).replace("\n", " ")
            bullets.append(f"• {text[:MAX_LINE]}{'…' if len(text) > MAX_LINE else ''}")
        _textbox(
            slide, Inches(0.6), Inches(1.4), show.slide_width - Inches(1.2), Inches(5.6), bullets
        )


def _numbers(slide, table: Table, left, top, width) -> None:
    """The numbers a chart draws, in a small table beside it."""
    grid = slide.shapes.add_table(
        len(table.rows) + 1, len(table.header), left, top, width, Inches(0.35)
    ).table
    for r, row in enumerate([table.header, *table.rows]):
        for c, text in enumerate(row):
            cell = grid.cell(r, c)
            cell.text = clean(text)
            font = cell.text_frame.paragraphs[0].font
            font.size = Pt(11)
            font.color.rgb = _WHITE if r == 0 else _INK
            if r == 0:
                cell.fill.solid()
                cell.fill.fore_color.rgb = _BRAND


def _chart(show: Presentation, part: Part, png: bytes, numbers: Table | None) -> None:
    """The chart on the left, its numbers on the right."""
    slide = _slide(show, part.title)
    width = Inches(7.8)
    slide.shapes.add_picture(io.BytesIO(png), Inches(0.4), Inches(1.4), width)
    if numbers is not None:
        _numbers(slide, numbers, Inches(8.5), Inches(1.6), show.slide_width - Inches(9))
    if part.note:
        _textbox(
            slide,
            Inches(0.6),
            show.slide_height - Inches(0.8),
            show.slide_width - Inches(1.2),
            Inches(0.5),
            [part.note],
            12,
        ).paragraphs[0].font.color.rgb = _MUTED


def _letterhead(slide: Slide, slide_width: Length) -> None:
    """The crest, centred at the top of the cover, over the university's name."""
    height = Inches(1.0)
    width = Emu(round(letterhead.crest_width(height)))
    slide.shapes.add_picture(
        io.BytesIO(letterhead.crest_png()),
        Emu((slide_width - width) // 2),
        Inches(0.3),
        width,
        height,
    )
    box = slide.shapes.add_textbox(
        Inches(1), Inches(1.35), Emu(slide_width - Inches(2)), Inches(0.5)
    )
    paragraph = box.text_frame.paragraphs[0]
    paragraph.alignment = PP_ALIGN.CENTER
    run = paragraph.add_run()
    run.text = letterhead.UNIVERSITY
    run.font.name = letterhead.FONT
    run.font.size = Pt(letterhead.SIZE_PT)
    run.font.bold = True


def _cover(show: Presentation, report: Report) -> None:
    cover = show.slides.add_slide(show.slide_layouts[_TITLE_SLIDE])
    title, subtitle = cover.shapes.title, cover.placeholders[1]
    for shape, top, height in ((title, 2.0, 1.6), (subtitle, 3.7, 3.0)):
        shape.left, shape.top = Inches(1), Inches(top)
        shape.width, shape.height = show.slide_width - Inches(2), Inches(height)
    _letterhead(cover, show.slide_width)
    title.text = f"Research progress report\n{report.period}"
    subtitle.text = "\n".join(
        [
            clean(report.school),
            "Presentation to the Research Board",
            "Assistant Dean (Research)",
            report.scope,
            report.caveat,
        ]
    )
    for paragraph in subtitle.text_frame.paragraphs:
        paragraph.font.size = Pt(18)


def _outline(show: Presentation, report: Report) -> None:
    slide = _slide(show, "Outline")
    sections = [KEY_FIGURES, *(part.title for part in report.board)]
    lines = [f"{number}. {title}" for number, title in enumerate(sections, start=1)]
    _textbox(slide, Inches(0.8), Inches(1.4), Inches(8), Inches(5), lines, 20)
    _textbox(
        slide,
        Inches(0.6),
        show.slide_height - Inches(0.8),
        show.slide_width - Inches(1.2),
        Inches(0.5),
        [report.form_note],
        12,
    ).paragraphs[0].font.color.rgb = _MUTED


def _key_figures(show: Presentation, report: Report) -> None:
    slide = _slide(show, KEY_FIGURES)
    gap, top = Inches(0.3), Inches(1.8)
    width = (show.slide_width - Inches(1) - gap * (len(report.headline) - 1)) // len(
        report.headline
    )
    for index, figure in enumerate(report.headline):
        left = Inches(0.5) + index * (width + gap)
        tile = slide.shapes.add_shape(MSO_SHAPE.ROUNDED_RECTANGLE, left, top, width, Inches(3))
        tile.fill.solid()
        tile.fill.fore_color.rgb = _TILE
        tile.line.fill.background()
        frame = tile.text_frame
        frame.word_wrap = True
        for number, (text, size, colour) in enumerate(
            (
                (figure["label"], 16, _INK),
                (figure["value"], 40, _BRAND),
                (figure["note"], 12, _MUTED),
            )
        ):
            paragraph = frame.paragraphs[0] if number == 0 else frame.add_paragraph()
            paragraph.text = clean(text)
            paragraph.alignment = PP_ALIGN.CENTER
            paragraph.font.size = Pt(size)
            paragraph.font.bold = number == 1
            paragraph.font.color.rgb = colour


def _closing(show: Presentation) -> None:
    slide = _slide(show, CLOSING)
    _textbox(
        slide, Inches(0.8), Inches(2.6), Inches(11), Inches(1.5), ["Questions and discussion"], 28
    )


def to_pptx(report: Report) -> bytes:
    images = render_all(report)
    show = Presentation()
    show.slide_width, show.slide_height = Inches(13.333), Inches(7.5)
    show.core_properties.title = f"Research progress report, {report.period}"
    show.core_properties.author = "iHub Analytics"
    _cover(show, report)
    _outline(show, report)
    _key_figures(show, report)
    numbers = {part.chart.key: part.table for part in report.summary if part.chart}
    for part in report.board:
        if part.chart:
            _chart(show, part, images[part.chart.key], numbers[part.chart.key])
        if part.table:
            _table(show, f"{part.title}: by department" if part.chart else part.title, part.table)
        if part.lists:
            _lists(show, part)
    _closing(show)
    buffer = io.BytesIO()
    show.save(buffer)
    return buffer.getvalue()
