"""Find the harvested publication a staff member is reporting, so they can link it (ADR-026).

The search reads only the research data iHub has already harvested (OpenAlex, ORCID, the
repository and the OJS journals) and never calls a source. It follows the pipeline's matching
order: an exact DOI first, then the normalised title with the year and the first author's
surname, then very similar titles. Each candidate lists the sources that hold it, each source's
own record and link, and the values on which the sources disagree.

A match is only a suggestion: staff choose whether to use it, and using it never changes the
research data.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Protocol

from ihub.mart import publication_matching as queries
from ihub.mart._duckdb import MartUnavailableError
from ihub.reporting.suggestions import mart_type, plain
from ihub.staff.names import name_words

MAX_CANDIDATES = 8
MIN_TITLE = 10  # a shorter title ("Editorial") matches too much to be worth suggesting

#: How a candidate matched, best first.
BASES = ("doi", "title_year_author", "title_year", "title", "similar_title")


class IndexUnavailableError(Exception):
    """The research data cannot be read just now (not built, or not installed yet)."""


@dataclass(frozen=True)
class MatchQuery:
    doi: str | None = None  # already normalised: 10.x/y in lower case
    title: str = ""
    year: int | None = None
    first_author: str = ""


@dataclass(frozen=True)
class SourceRecordInfo:
    """One harvested record and what that source says about the publication."""

    source_system: str
    source_name: str
    source_record_id: str
    url: str | None
    title: str | None = None
    doi: str | None = None
    year: int | None = None
    venue: str | None = None


@dataclass(frozen=True)
class Candidate:
    """A publication in the research data that may be the one being reported."""

    title: str
    doi: str | None
    year: int | None
    publication_type: str
    venue: str | None
    url: str | None
    authors: list[str]
    basis: str  # one of BASES
    #: The first authors' surnames differ: perhaps a different work with the same title.
    other_first_author: bool
    records: list[SourceRecordInfo]
    #: Field -> [{"value", "sources"}], only for the fields on which the sources disagree.
    differences: dict[str, list[dict[str, Any]]] = field(default_factory=dict)


@dataclass(frozen=True)
class MatchResult:
    #: The sources searched; empty when the research data could not be read.
    searched: list[str]
    candidates: list[Candidate]
    available: bool = True
    #: Known sources that hold no records here, so could not be searched.
    not_searched: list[str] = field(default_factory=list)
    #: Whether a publication with the DOI asked for was found; None when none was asked for
    #: or the research data could not be read.
    doi_found: bool | None = None


class PublicationIndex(Protocol):
    """What reporting may ask of the harvested research data. Read-only."""

    def match(self, query: MatchQuery) -> MatchResult: ...

    def records(self, refs: list[tuple[str, str]]) -> list[SourceRecordInfo]:
        """The named records that exist; :class:`IndexUnavailableError` if it cannot tell."""
        ...


class NoIndex:
    """Where no research data is connected: it says so, rather than finding nothing."""

    def match(self, query: MatchQuery) -> MatchResult:
        return MatchResult(searched=[], candidates=[], available=False)

    def records(self, refs: list[tuple[str, str]]) -> list[SourceRecordInfo]:
        raise IndexUnavailableError


def surname(name: str) -> str:
    """The family name of "Family, Given" or "Given Family", as plain letters."""
    family = name.split(",", 1)[0] if "," in name else (name.split() or [""])[-1]
    return "".join(name_words(family))


def _other_doi(candidate: Candidate, doi: str) -> bool:
    """Whether the candidate is known by DOIs only, none of them ``doi``: another work.

    A title left in the form (from a dropped PDF, say) must not offer a different
    publication than the DOI typed. A candidate with no DOI at all may still be the one.
    """
    known = {d.lower() for d in [candidate.doi, *(r.doi for r in candidate.records)] if d}
    return bool(known) and doi not in known


def _title_key(text: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", plain(str(text))).strip()


def differences(records: list[SourceRecordInfo]) -> dict[str, list[dict[str, Any]]]:
    """For title, DOI, year and venue: each distinct value with the sources that give it, when
    the sources give more than one, the commonest first. Values differing only in case or
    punctuation agree.
    """
    keyed: dict[str, Callable[[Any], Any]] = {
        "title": _title_key,
        "doi": lambda value: str(value).lower(),
        "year": lambda value: value,
        "venue": _title_key,
    }
    found: dict[str, list[dict[str, Any]]] = {}
    for name, key_of in keyed.items():
        groups: dict[Any, dict[str, Any]] = {}
        for record in records:
            value = getattr(record, name)
            if value in (None, ""):
                continue
            group = groups.setdefault(key_of(value), {"value": value, "sources": []})
            if record.source_name not in group["sources"]:
                group["sources"].append(record.source_name)
        if len(groups) > 1:  # the value most sources give first
            found[name] = sorted(groups.values(), key=lambda g: -len(g["sources"]))
    return found


class MartPublicationIndex:
    """The research mart as a :class:`PublicationIndex`."""

    def __init__(self, database_path: Callable[[], Path]) -> None:
        self._database_path = database_path

    def match(self, query: MatchQuery) -> MatchResult:
        try:
            return self._match(self._database_path(), query)
        except MartUnavailableError:
            return MatchResult(searched=[], candidates=[], available=False)

    def _match(self, db: Path, query: MatchQuery) -> MatchResult:
        searched, not_searched = queries.searchable_sources(db)
        by_doi = queries.keys_by_doi(db, query.doi, MAX_CANDIDATES) if query.doi else []
        title = " ".join(query.title.split())
        by_title = (
            queries.keys_by_title(db, title, query.year, MAX_CANDIDATES)
            if len(title) >= MIN_TITLE
            else []
        )
        doi_found = bool(by_doi) if query.doi else None
        keys = list(dict.fromkeys([*by_doi, *(key for key, _ in by_title)]))[:MAX_CANDIDATES]
        if not keys:
            return MatchResult(
                searched=searched, candidates=[], not_searched=not_searched, doi_found=doi_found
            )
        exact = {key for key, is_exact in by_title if is_exact}
        described = {row["publication_key"]: row for row in queries.publications(db, keys)}
        names = queries.authors(db, keys)
        records: dict[str, list[SourceRecordInfo]] = {}
        for row in queries.source_records(db, keys):
            records.setdefault(row.pop("publication_key"), []).append(SourceRecordInfo(**row))
        wanted = surname(query.first_author) if query.first_author.strip() else ""

        candidates = []
        for key in keys:
            row = described.get(key)
            if row is None:
                continue
            authors = names.get(key, [])
            theirs = surname(authors[0]) if authors else ""
            compared = bool(wanted and theirs)
            same_author = compared and wanted == theirs
            same_year = query.year is not None and row["year"] == query.year
            if key in by_doi:
                basis = "doi"
            elif key not in exact:
                basis = "similar_title"
            elif same_year and same_author:
                basis = "title_year_author"
            else:
                basis = "title_year" if same_year else "title"
            found = records.get(key, [])
            candidates.append(
                Candidate(
                    title=str(row["title"]),
                    doi=row["doi"],
                    year=row["year"],
                    publication_type=mart_type(str(row["type_label"])),
                    venue=row["venue"],
                    url=row["url"],
                    authors=authors,
                    basis=basis,
                    other_first_author=compared and not same_author,
                    records=found,
                    differences=differences(found),
                )
            )
        if query.doi:
            candidates = [c for c in candidates if not _other_doi(c, query.doi)]
        candidates.sort(key=lambda c: (BASES.index(c.basis), c.other_first_author))
        return MatchResult(
            searched=searched,
            candidates=candidates,
            not_searched=not_searched,
            doi_found=doi_found,
        )

    def records(self, refs: list[tuple[str, str]]) -> list[SourceRecordInfo]:
        try:
            rows = queries.records_by_id(self._database_path(), refs)
        except MartUnavailableError as error:
            raise IndexUnavailableError from error
        for row in rows:
            row.pop("publication_key")
        return [SourceRecordInfo(**row) for row in rows]
