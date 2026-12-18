"""Read-only queries that suggest publications and authors for quarterly reports (ADR-019)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, LiteralString

from ihub.mart._duckdb import fetch
from ihub.mart._sql import compose

_COLUMNS: Final = """
    SELECT DISTINCT p.publication_key, p.title, t.type_label, f.year_key, p.doi,
           p.primary_record_url
    FROM marts.fact_publication AS f
    JOIN marts.dim_publication AS p USING (publication_key)
    JOIN marts.dim_publication_type AS t USING (type_key)
"""
_ORDER: Final = " ORDER BY p.title, p.publication_key LIMIT ?"


def _rows(db_path: Path, sql: LiteralString, params: Sequence[Any]) -> list[dict[str, Any]]:
    keys = ("publication_key", "title", "type_label", "year", "doi", "url")
    return [dict(zip(keys, row, strict=True)) for row in fetch(db_path, sql, params)]


def publications_by_authors(
    db_path: Path, author_keys: Sequence[str], year: int, limit: int
) -> list[dict[str, Any]]:
    """Publications of ``year`` with any of these authors."""
    if not author_keys:
        return []
    sql = (
        _COLUMNS
        + " JOIN marts.fact_authorship AS a ON a.publication_key = f.publication_key"
        + " WHERE f.year_key = ? AND list_contains(?, a.author_key)"
        + _ORDER
    )
    return _rows(db_path, sql, [year, list(author_keys), limit])


def publications_matching(db_path: Path, text: str, year: int, limit: int) -> list[dict[str, Any]]:
    """Publications of ``year`` whose title or DOI contains ``text``."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    pattern = f"%{escaped}%"
    sql = (
        _COLUMNS
        + " WHERE f.year_key = ?"
        + " AND (p.title ILIKE ? ESCAPE '\\' OR p.doi ILIKE ? ESCAPE '\\')"
        + _ORDER
    )
    return _rows(db_path, sql, [year, pattern, pattern, limit])


#: Placeholder authors the mart adds so every publication has a row (fact_authorship).
PLACEHOLDER_AUTHORS = ("No author listed", "Unknown author")


def authors_named(db_path: Path, text: str, limit: int) -> list[dict[str, Any]]:
    """Authors whose name contains ``text`` (given in lower case without accents).

    UNZA's authors come first, then names that start with it. One row per name, with an
    ORCID iD where one is known.
    """
    plain_name = "strip_accents(lower(author_name))"
    sql = compose(
        """
        SELECT author_name, min(orcid_id) AS orcid, bool_or(is_unza_author) AS unza,
               bool_or(starts_with({plain_name}, ?)) AS starts
        FROM marts.dim_author
        WHERE {plain_name} LIKE ? ESCAPE '\\' AND NOT list_contains(?, author_name)
        GROUP BY author_name
        ORDER BY unza DESC, starts DESC, author_name
        LIMIT ?
    """,
        plain_name=plain_name,
    )
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    rows = fetch(db_path, sql, [text, f"%{escaped}%", list(PLACEHOLDER_AUTHORS), limit])
    return [
        {"name": str(name), "orcid": orcid, "unza": bool(unza)} for name, orcid, unza, _ in rows
    ]
