"""The university heading at the top of every report, in every format (ADR-035).

One place says what the heading is: the University of Zambia's crest, then its name in
Times New Roman, 16 point, bold and centred. The Word, PDF, slide and Excel writers each
draw it with their own library, from these values, so the four files match.
"""

from __future__ import annotations

from functools import cache
from importlib.resources import files

UNIVERSITY = "University of Zambia"
FONT = "Times New Roman"
#: ReportLab's built-in name for Times New Roman, bold (no font file is needed).
PDF_FONT = "Times-Bold"
SIZE_PT = 16
#: The crest's size in pixels; drawings keep this shape.
CREST_PIXELS = (179, 240)


@cache
def crest_png() -> bytes:
    """The University of Zambia's crest, a PNG shipped with the package."""
    return files("ihub.reporting").joinpath("assets", "unza.png").read_bytes()


def crest_width(height: float) -> float:
    """The crest's width at ``height``, in the same unit, keeping its shape."""
    width, tall = CREST_PIXELS
    return height * width / tall
