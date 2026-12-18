"""Read-only queries that find harvested publications for a publication being reported (ADR-026).

They follow the pipeline's matching rules (int_publications__source_records): the DOI first,
then the normalised title with the year and the first author's surname, compared by the caller.
Titles are normalised here, in DuckDB, with the expression of the ``normalise_title`` macro, so
a title typed in the form and a harvested title are reduced by exactly the same rule.

Nothing here writes: the database is opened read-only by :func:`ihub.mart._duckdb.fetch`.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any, Final, LiteralString

from ihub.mart._duckdb import fetch
from ihub.mart._sql import compose
from ihub.mart.reporting import PLACEHOLDER_AUTHORS

#: SQL for the normalise_title macro (transform/macros), applied to ``{}``.
_NORMALISE: Final = (
    "nullif(trim(regexp_replace(strip_accents(lower({})), '[^a-z0-9]+', ' ', 'g')), '')"
)
#: Per-record columns added to bridge_publication_source by ADR-026; older databases lack them.
_RECORD_DETAIL: Final = ("title", "doi", "year", "venue_name")


def has_record_detail(db_path: Path) -> bool:
    """True when the database holds each source record's own title, DOI, year and venue."""
    rows = fetch(
        db_path,
        "SELECT column_name FROM information_schema.columns "
        "WHERE table_schema = 'marts' AND table_name = 'bridge_publication_source'",
    )
    return set(_RECORD_DETAIL) <= {str(row[0]) for row in rows}


def keys_by_doi(db_path: Path, doi: str, limit: int) -> list[str]:
    """Publications whose DOI, or one of whose source records' DOI, is ``doi`` (lower case)."""
    sql = "SELECT publication_key FROM marts.dim_publication WHERE lower(doi) = ?"
    params: list[Any] = [doi]
    if has_record_detail(db_path):
        sql += (
            " UNION SELECT publication_key FROM marts.bridge_publication_source"
            " WHERE lower(doi) = ?"
        )
        params.append(doi)
    rows = fetch(
        db_path,
        compose("SELECT DISTINCT * FROM ({sql}) ORDER BY 1 LIMIT ?", sql=sql),
        [*params, limit],
    )
    return [str(row[0]) for row in rows]


def keys_by_title(
    db_path: Path, title: str, year: int | None, limit: int, similarity: float = 0.93
) -> list[tuple[str, bool]]:
    """``(publication_key, exact)`` for publications with the same or a very similar title.

    The same: the normalised title equals ``title``'s. Very similar, given a year: Jaro-Winkler
    at least ``similarity`` and dated within a year of it. Exact matches come first.
    """
    near = "OR (jaro_winkler_similarity(scored.t, given.t) >= ? AND scored.y BETWEEN ? AND ?)"
    sql = compose(
        """
        WITH given AS (SELECT {given} AS t),
        scored AS (
            SELECT p.publication_key, {title} AS t, f.year_key AS y
            FROM marts.dim_publication AS p
            JOIN marts.fact_publication AS f USING (publication_key)
        )
        SELECT publication_key, scored.t = given.t AS exact
        FROM scored, given
        WHERE given.t IS NOT NULL AND (scored.t = given.t {near})
        ORDER BY exact DESC, jaro_winkler_similarity(scored.t, given.t) DESC, publication_key
        LIMIT ?
        """,
        given=_NORMALISE.format("?"),
        title=_NORMALISE.format("p.title"),
        near=near if year is not None else "",
    )
    params: list[Any] = [title]
    if year is not None:
        params += [similarity, year - 1, year + 1]
    rows = fetch(db_path, sql, [*params, limit])
    return [(str(key), bool(exact)) for key, exact in rows]


def publications(db_path: Path, keys: Sequence[str]) -> list[dict[str, Any]]:
    """The de-duplicated description of each publication: title, DOI, year, type and venue."""
    if not keys:
        return []
    sql = """
        SELECT p.publication_key, p.title, p.doi, f.year_key, t.type_label,
               nullif(v.venue_name, 'Unknown venue'), p.primary_record_url
        FROM marts.fact_publication AS f
        JOIN marts.dim_publication AS p USING (publication_key)
        JOIN marts.dim_publication_type AS t USING (type_key)
        LEFT JOIN marts.dim_venue AS v USING (venue_key)
        WHERE list_contains(?, f.publication_key)
    """
    names = ("publication_key", "title", "doi", "year", "type_label", "venue", "url")
    return [dict(zip(names, row, strict=True)) for row in fetch(db_path, sql, [list(keys)])]


def authors(db_path: Path, keys: Sequence[str]) -> dict[str, list[str]]:
    """The named authors of each publication, in author order."""
    if not keys:
        return {}
    sql = """
        SELECT a.publication_key, d.author_name, min(a.author_position) AS position
        FROM marts.fact_authorship AS a
        JOIN marts.dim_author AS d USING (author_key)
        WHERE list_contains(?, a.publication_key) AND NOT list_contains(?, d.author_name)
        GROUP BY a.publication_key, d.author_name
        ORDER BY a.publication_key, position NULLS LAST, d.author_name
    """
    found: dict[str, list[str]] = {}
    for key, name, _ in fetch(db_path, sql, [list(keys), list(PLACEHOLDER_AUTHORS)]):
        found.setdefault(str(key), []).append(str(name))
    return found


def _records(db_path: Path, where: LiteralString, params: Sequence[Any]) -> list[dict[str, Any]]:
    detail = has_record_detail(db_path)
    extra = ", b.title, b.doi, b.year, b.venue_name" if detail else ""
    sql = compose(
        """
        SELECT b.publication_key, s.source_system, s.source_name, b.source_record_id,
               b.source_url{extra}
        FROM marts.bridge_publication_source AS b
        JOIN marts.dim_source_system AS s USING (source_system_key)
        WHERE {where}
        ORDER BY b.publication_key, s.source_system, b.source_record_id
    """,
        extra=extra,
        where=where,
    )
    names = ["publication_key", "source_system", "source_name", "source_record_id", "url"]
    if detail:
        names += ["title", "doi", "year", "venue"]
    rows = [dict(zip(names, row, strict=True)) for row in fetch(db_path, sql, params)]
    for row in rows:
        for name in ("title", "doi", "year", "venue"):
            row.setdefault(name, None)
    return rows


def source_records(db_path: Path, keys: Sequence[str]) -> list[dict[str, Any]]:
    """Every source record behind these publications, with what that source says, where known."""
    if not keys:
        return []
    return _records(db_path, "list_contains(?, b.publication_key)", [list(keys)])


def records_by_id(db_path: Path, refs: Sequence[tuple[str, str]]) -> list[dict[str, Any]]:
    """The source records named by ``(source_system, source_record_id)`` that exist."""
    if not refs:
        return []
    wanted = [f"{system}\x1f{record_id}" for system, record_id in refs]
    return _records(
        db_path, "list_contains(?, s.source_system || chr(31) || b.source_record_id)", [wanted]
    )


def searchable_sources(db_path: Path) -> tuple[list[str], list[str]]:
    """The names of the sources with publication records, and of those with none.

    A source has none when it was not harvested yet or not reachable at the last run. Each
    list is in name order.
    """
    sql = """
        SELECT s.source_name, count(b.source_record_id) > 0
        FROM marts.dim_source_system AS s
        LEFT JOIN marts.bridge_publication_source AS b USING (source_system_key)
        GROUP BY s.source_name
    """
    rows = fetch(db_path, sql)
    held = sorted((str(name) for name, has in rows if has), key=str.casefold)
    empty = sorted((str(name) for name, has in rows if not has), key=str.casefold)
    return held, empty
