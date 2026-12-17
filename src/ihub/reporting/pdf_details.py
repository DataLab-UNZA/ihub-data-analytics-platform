"""Read a publication's details from its PDF, to propose them for review (ADR-027).

The file is read in memory with pypdf and dropped as soon as the details are taken: it is never
written to disk, kept, logged or sent to any other service. Only the document's own properties
(its information dictionary and XMP metadata) and the text of its first pages are read.

Nothing here decides anything: each value is a proposal with the place it was found, and staff
choose which to apply. A value that is not certainly right (a document property left over from
a word processor, say) is left out rather than proposed.
"""

from __future__ import annotations

import html
import io
import logging
import re
from dataclasses import dataclass, field
from typing import Any

from pypdf import PdfReader

from ihub.reporting.payloads import normalise_doi

MAX_PDF_BYTES = 20 * 1024 * 1024
PAGES_READ = 2
MAX_TEXT = 20_000  # characters of page text searched
MAX_XMP = 512 * 1024
MAX_AUTHORS = 50

# Where a value was found, as shown to staff.
PROPERTIES = "document properties"
XMP = "embedded metadata (XMP)"
FIRST_PAGES = "text of the first pages"

_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_PUBLISHED = re.compile(
    r"\b(?:published|accepted|received)(?:\s+online)?\s*:?\s*"
    r"(?:\d{1,2}\s+[A-Za-z]+\s+|[A-Za-z]+\s+\d{1,2},?\s+)?((?:19|20)\d{2})\b",
    re.IGNORECASE,
)
#: Document properties that are a program's or account's name, never an author's or a title.
_NOT_A_NAME = re.compile(
    r"^(anonymous|admin(istrator)?|user|owner|unknown|author|default|guest|staff|"
    r"microsoft.*|word|writer|latex|pdf.*|acrobat.*|creator|.*\.(docx?|pdf|tex|odt))$",
    re.IGNORECASE,
)
_NOT_A_TITLE = re.compile(
    r"^(untitled.*|microsoft word.*|document\d*|slide \d+|.*\.(docx?|pdf|tex|odt|rtf)|title)$",
    re.IGNORECASE,
)

log = logging.getLogger(__name__)


class PdfUnreadableError(ValueError):
    """The bytes are not a PDF that can be read here; the message says why, for staff."""


@dataclass(frozen=True)
class Proposal:
    field: str
    value: Any
    source: str


@dataclass(frozen=True)
class PdfDetails:
    pages: int
    proposals: list[Proposal] = field(default_factory=list)


def looks_like_pdf(data: bytes) -> bool:
    """PDFs start with %PDF- (some tools put a few bytes before it)."""
    return b"%PDF-" in data[:1024]


def _text(value: Any, limit: int = 500) -> str:
    return " ".join(str(value or "").split())[:limit]


def _title(value: Any) -> str | None:
    title = _text(value)
    if len(title) < 5 or _NOT_A_TITLE.match(title):
        return None
    return title


def _name(value: Any) -> str | None:
    name = _text(value, 300).strip(" ,;")
    if len(name) < 3 or _NOT_A_NAME.match(name) or re.search(r"[\d@/\\]", name):
        return None
    if not re.search(r"[^\W\d_]{2,}", name):  # at least one word of letters
        return None
    return name


def _authors_of_property(value: Any) -> list[str]:
    """The /Author property: one name, or names separated by ";" or "and" (a comma may be
    inside "Family, Given", so it separates names only when each part has two words).
    """
    text = _text(value, 3000)
    parts = re.split(r"\s*;\s*|\s+and\s+|\s*&\s*", text)
    if len(parts) == 1 and "," in text:
        pieces = [p.strip() for p in text.split(",")]
        if len(pieces) > 1 and all(len(p.split()) >= 2 for p in pieces):
            parts = pieces
    return [name for part in parts if (name := _name(part))]


def _first_doi(text: str) -> str | None:
    for found in _DOI.finditer(text):
        doi = normalise_doi(found.group(1).rstrip(".,;)]}"))
        if doi:
            return doi
    return None


def _xmp_text(raw: str, tag: str) -> str | None:
    """A PRISM or similar value from raw XMP, as an element or an attribute, any version."""
    found = re.search(rf"<{tag}>([^<]{{1,500}})</{tag}>", raw) or re.search(
        rf'\b{tag}="([^"]{{1,500}})"', raw
    )
    return html.unescape(_text(found.group(1))) if found else None


def _raw_xmp(reader: PdfReader) -> str:
    try:
        stream = reader.trailer["/Root"].get("/Metadata")
        if stream is None:
            return ""
        return stream.get_object().get_data()[:MAX_XMP].decode("utf-8", "replace")
    except Exception:  # damaged metadata is simply not used
        return ""


def _first(values: Any) -> Any:
    if isinstance(values, dict):  # dc:title is a language alternative
        return values.get("x-default") or next(iter(values.values()), None)
    if isinstance(values, list):
        return values[0] if values else None
    return values


def extract(data: bytes) -> PdfDetails:
    """The details proposed for the PDF in ``data``. Raises :class:`PdfUnreadableError`."""
    if not data:
        raise PdfUnreadableError("The file is empty.")
    if len(data) > MAX_PDF_BYTES:
        raise PdfUnreadableError("The PDF must be 20 MB or smaller.")
    if not looks_like_pdf(data):
        raise PdfUnreadableError("That file is not a PDF.")
    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted and not reader.decrypt(""):
            raise PdfUnreadableError("The PDF is password-protected. Enter the details by hand.")
        pages = len(reader.pages)
    except PdfUnreadableError:
        raise
    except Exception as error:  # any failure of a damaged file is the same to staff
        log.info("PDF not readable: %s", type(error).__name__)
        raise PdfUnreadableError("The PDF could not be read. Enter the details by hand.") from None

    found: dict[str, Proposal] = {}

    def propose(name: str, value: Any, source: str) -> None:
        if value not in (None, "", []) and name not in found:
            found[name] = Proposal(name, value, source)

    # 1. XMP, written by publishers more carefully than the information dictionary.
    raw = _raw_xmp(reader)
    xmp = None
    try:
        xmp = reader.xmp_metadata
    except Exception:
        xmp = None
    if xmp is not None:
        try:
            propose("title", _title(_first(xmp.dc_title)), XMP)
            creators = [n for c in (xmp.dc_creator or [])[:MAX_AUTHORS] if (n := _name(c))]
            propose("authors", creators, XMP)
            identifiers = xmp.dc_identifier or []
            if isinstance(identifiers, str):  # one identifier, not a list of them
                identifiers = [identifiers]
            for identifier in identifiers[:20]:
                propose("doi", _first_doi(str(identifier)), XMP)
        except Exception:
            pass
    if raw:
        propose("doi", _first_doi(_xmp_text(raw, "prism:doi") or ""), XMP)
        propose("doi", _first_doi(_xmp_text(raw, "dc:identifier") or ""), XMP)
        propose("journal", _xmp_text(raw, "prism:publicationName"), XMP)
        propose("volume", (_xmp_text(raw, "prism:volume") or "")[:50], XMP)
        propose("issue", (_xmp_text(raw, "prism:number") or "")[:50], XMP)
        start, end = _xmp_text(raw, "prism:startingPage"), _xmp_text(raw, "prism:endingPage")
        propose("pages", (f"{start}-{end}" if start and end else start or "")[:50], XMP)
        for tag in ("prism:coverDate", "prism:publicationDate", "prism:coverDisplayDate"):
            year = re.search(r"\b((?:19|20)\d{2})\b", _xmp_text(raw, tag) or "")
            propose("year", int(year.group(1)) if year else None, XMP)

    # 2. The information dictionary.
    try:
        info = reader.metadata or {}
    except Exception:
        info = {}
    propose("title", _title(info.get("/Title")), PROPERTIES)
    propose("authors", _authors_of_property(info.get("/Author"))[:MAX_AUTHORS], PROPERTIES)
    propose("doi", _first_doi(_text(info.get("/doi") or info.get("/Subject"), 1000)), PROPERTIES)

    # 3. The text of the first pages: a DOI, and the year it was published.
    text = ""
    for page in reader.pages[:PAGES_READ]:
        try:
            text += (page.extract_text() or "") + "\n"
        except Exception:  # a page that cannot be read is skipped
            continue
        if len(text) >= MAX_TEXT:
            break
    text = text[:MAX_TEXT]
    propose("doi", _first_doi(text), FIRST_PAGES)
    published = _PUBLISHED.search(text)
    propose("year", int(published.group(1)) if published else None, FIRST_PAGES)

    if "journal" in found:  # only an article has a journal
        propose("publication_type", "journal_article", found["journal"].source)
    order = ("title", "publication_type", "authors", "year", "doi", "journal", "volume", "issue")
    proposals = sorted(
        found.values(), key=lambda p: order.index(p.field) if p.field in order else 9
    )
    return PdfDetails(pages=pages, proposals=proposals)
