"""Read-only queries that suggest publications to people filing a quarterly report (ADR-019)."""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ihub.mart._duckdb import fetch

_COLUMNS = """
    SELECT DISTINCT p.publication_key, p.title, t.type_label, f.year_key, p.doi,
           p.primary_record_url
    FROM marts.fact_publication AS f
    JOIN marts.dim_publication AS p USING (publication_key)
    JOIN marts.dim_publication_type AS t USING (type_key)
"""
_ORDER = " ORDER BY p.title, p.publication_key LIMIT ?"


def _rows(db_path: Path, sql: str, params: Sequence[Any]) -> list[dict[str, Any]]:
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
