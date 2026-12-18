"""Hostile PDFs written byte by byte, for the sandbox tests (ADR-033). None is committed."""

from __future__ import annotations

import zlib


def _pdf(objects: list[bytes]) -> bytes:
    """A PDF with ``objects`` numbered from 1 (object 1 is the catalogue) and a correct xref."""
    out = bytearray(b"%PDF-1.7\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def page_tree_bomb(fanout: int, depth: int) -> bytes:
    """A page tree in which each level lists the next level's one node ``fanout`` times.

    The file has ``depth + 2`` small objects, but a reader that walks the tree visits
    ``fanout ** depth`` pages: with 20 and 8, twenty-five billion. It never ends.
    """
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    for level in range(depth):
        child = len(objects) + 2
        kids = b" ".join(b"%d 0 R" % child for _ in range(fanout))
        count = fanout ** (depth - level)
        objects.append(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, count))
    objects.append(b"<< /Type /Page /MediaBox [0 0 10 10] >>")
    return _pdf(objects)


def text_flood(megabytes: int, *, compressed: bool = False) -> bytes:
    """One page whose content is ``megabytes`` of tiny text-drawing commands.

    Reading its text costs about a second of CPU and 40 MB of memory per megabyte. Compressed,
    50 MB of commands fit in a file of about 100 KB: read in the API, it would take a minute
    and gigabytes of memory.
    """
    draw = b"BT /F1 1 Tf 1 1 Td (a) Tj ET\n"
    content = draw * (megabytes * 1024 * 1024 // len(draw))
    flate = b""
    if compressed:
        content, flate = zlib.compress(content, 9), b" /Filter /FlateDecode"
    font = b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"
    return _pdf(
        [
            b"<< /Type /Catalog /Pages 2 0 R >>",
            b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 10 10] /Contents 4 0 R"
            b" /Resources << /Font << /F1 5 0 R >> >> >>",
            b"<< /Length %d%s >>\nstream\n" % (len(content), flate) + content + b"\nendstream",
            font,
        ]
    )
