"""Publications the research data already holds, offered so that staff confirm, not retype.

"Yours" are found by matching the signed-in person's name against UNZA author names. A name is
not proof of identity, so nothing is added automatically: the person picks the ones to report.
The research data records the year of a publication, not its quarter.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ihub.mart import reporting, staff_links
from ihub.mart._duckdb import MartUnavailableError
from ihub.reporting.payloads import PublicationType
from ihub.staff.names import name_words

MAX_SUGGESTIONS = 50
MIN_SEARCH = 3
MAX_AUTHOR_SUGGESTIONS = 10
MIN_AUTHOR_SEARCH = 2

#: Research-mart publication types -> the reporting types. Anything else is "other".
_TYPES = {
    "Article": PublicationType.JOURNAL_ARTICLE,
    "Review": PublicationType.JOURNAL_ARTICLE,
    "Letter": PublicationType.JOURNAL_ARTICLE,
    "Editorial": PublicationType.JOURNAL_ARTICLE,
    "Conference paper": PublicationType.CONFERENCE_PAPER,
    "Book": PublicationType.BOOK,
    "Book chapter": PublicationType.BOOK_CHAPTER,
    "Dissertation": PublicationType.THESIS,
}


def mart_type(type_label: str) -> str:
    """The reporting publication kind for a research-mart type label."""
    return _TYPES.get(type_label, PublicationType.OTHER).value


@dataclass(frozen=True)
class Suggestion:
    title: str
    publication_type: str
    year: int
    doi: str | None
    url: str | None


#: (the person's name or None, year, search text) -> suggestions.
PublicationFinder = Callable[[str | None, int, str], list[Suggestion]]


@dataclass(frozen=True)
class AuthorSuggestion:
    """An author already in the research data, offered while a name is typed."""

    name: str
    orcid: str | None
    unza: bool


#: Typed text -> authors whose name contains it.
AuthorFinder = Callable[[str], list[AuthorSuggestion]]


def plain(text: str) -> str:
    """Lower case without accents, single-spaced, so "ALÍCE  m" finds "Alice Mwansa"."""
    decomposed = unicodedata.normalize("NFKD", text)
    kept = "".join(c for c in decomposed if not unicodedata.combining(c)).lower()
    return " ".join(kept.split())


def mart_author_finder(database_path: Callable[[], Path]) -> AuthorFinder:
    """Authors in the research mart. Nothing is suggested, rather than an error shown, when the
    research data is not there: a name can always be typed.
    """

    def find(text: str) -> list[AuthorSuggestion]:
        wanted = plain(text)
        if len(wanted) < MIN_AUTHOR_SEARCH:
            return []
        try:
            rows = reporting.authors_named(database_path(), wanted, MAX_AUTHOR_SUGGESTIONS)
        except MartUnavailableError:
            return []
        return [AuthorSuggestion(**row) for row in rows]

    return find


def same_person(name: str, author: str) -> bool:
    """True when the two names share at least two words and one contains all of the other's."""
    mine = {word for word in name_words(name) if len(word) > 1}
    theirs = {word for word in name_words(author) if len(word) > 1}
    shared = mine & theirs
    return len(shared) >= 2 and (mine <= theirs or theirs <= mine)


def _suggestion(row: dict[str, Any]) -> Suggestion | None:
    title = " ".join(str(row["title"] or "").split())[:500]
    if not title:
        return None
    url = str(row["url"] or "")
    return Suggestion(
        title=title,
        publication_type=_TYPES.get(str(row["type_label"]), PublicationType.OTHER),
        year=int(row["year"]),
        doi=row["doi"] or None,
        url=url if url.startswith(("https://", "http://")) and len(url) <= 500 else None,
    )


def mart_publication_finder(database_path: Callable[[], Path]) -> PublicationFinder:
    """Find publications in the research mart: by search text if given, else by the name."""

    def find(name: str | None, year: int, search: str) -> list[Suggestion]:
        db = database_path()
        text = " ".join(search.split())
        if text:
            if len(text) < MIN_SEARCH:
                return []
            rows = reporting.publications_matching(db, text, year, MAX_SUGGESTIONS)
        elif name:
            mine = [
                key for key, author in staff_links.unza_authors(db) if same_person(name, author)
            ]
            rows = reporting.publications_by_authors(db, mine, year, MAX_SUGGESTIONS)
        else:
            rows = []
        return [found for row in rows if (found := _suggestion(row)) is not None]

    return find
