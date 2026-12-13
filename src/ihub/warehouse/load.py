"""Copies the research mart from the DuckDB file into PostgreSQL (ADR-024).

Every table of the copied DuckDB schemas (``marts`` and ``meta``) becomes a table of the same
name in PostgreSQL, with matching column types; nested types become ``jsonb``. The copy is
built in ``<schema>__loading`` and swapped in at the end, in one transaction, so a reader
never sees a half-loaded mart: until the commit it sees the previous one. The data release
loaded is written as the schema's comment.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import duckdb
import psycopg
from psycopg import sql
from psycopg.types.json import Jsonb

#: The DuckDB schemas copied: the star schema, and the pipeline's run information.
SCHEMAS: tuple[str, ...] = ("marts", "meta")
BATCH_ROWS = 10_000

_SIMPLE_TYPES = {
    "VARCHAR": "text",
    "BOOLEAN": "boolean",
    "TINYINT": "smallint",
    "SMALLINT": "smallint",
    "INTEGER": "integer",
    "BIGINT": "bigint",
    "HUGEINT": "numeric",
    "UTINYINT": "smallint",
    "USMALLINT": "integer",
    "UINTEGER": "bigint",
    "UBIGINT": "numeric",
    "UHUGEINT": "numeric",
    "FLOAT": "real",
    "DOUBLE": "double precision",
    "DATE": "date",
    "TIME": "time",
    "TIMESTAMP": "timestamp",
    "TIMESTAMP WITH TIME ZONE": "timestamptz",
    "INTERVAL": "interval",
    "UUID": "uuid",
    "BLOB": "bytea",
    "JSON": "jsonb",
}
_DECIMAL = re.compile(r"^DECIMAL\((\d+),\s*(\d+)\)$")
_NESTED = re.compile(r"(\[\]|\[\d+\])$|^(STRUCT|MAP|UNION)\(")


@dataclass(frozen=True)
class Column:
    """One column: its name, its PostgreSQL type, and how a DuckDB value is written."""

    name: str
    pg_type: str
    convert: Callable[[Any], Any] | None = None


def _jsonb(value: Any) -> Jsonb | None:
    return None if value is None else Jsonb(value)


def column_for(name: str, duckdb_type: str) -> Column:
    """The PostgreSQL column for a DuckDB column. Unknown types become text."""
    upper = duckdb_type.strip().upper()
    if upper in _SIMPLE_TYPES:
        pg_type = _SIMPLE_TYPES[upper]
        return Column(name, pg_type, _jsonb if pg_type == "jsonb" else None)
    if match := _DECIMAL.match(upper):
        return Column(name, f"numeric({match[1]},{match[2]})")
    if _NESTED.search(upper):
        return Column(name, "jsonb", _jsonb)
    return Column(name, "text", lambda value: None if value is None else str(value))


@dataclass(frozen=True)
class LoadResult:
    """What a load copied: rows per ``schema.table``."""

    release: str
    rows: dict[str, int]

    @property
    def total_rows(self) -> int:
        return sum(self.rows.values())


def _quoted(name: str) -> str:
    """A DuckDB identifier, quoted (names come from DuckDB's own catalogue)."""
    return '"' + name.replace('"', '""') + '"'


def _tables(source: duckdb.DuckDBPyConnection, schema: str) -> list[str]:
    rows = source.execute(
        "SELECT table_name FROM information_schema.tables WHERE table_schema = ? "
        "ORDER BY table_name",
        [schema],
    ).fetchall()
    return [row[0] for row in rows]


def _columns(source: duckdb.DuckDBPyConnection, schema: str, table: str) -> list[Column]:
    rows = source.execute(
        "SELECT column_name, data_type FROM information_schema.columns "
        "WHERE table_schema = ? AND table_name = ? ORDER BY ordinal_position",
        [schema, table],
    ).fetchall()
    return [column_for(name, data_type) for name, data_type in rows]


def _copy_table(
    source: duckdb.DuckDBPyConnection,
    target: psycopg.Connection,
    schema: str,
    staging: str,
    table: str,
) -> int:
    columns = _columns(source, schema, table)
    target.execute(
        sql.SQL("CREATE TABLE {}.{} ({})").format(
            sql.Identifier(staging),
            sql.Identifier(table),
            sql.SQL(", ").join(
                sql.SQL("{} {}").format(sql.Identifier(c.name), sql.SQL(c.pg_type)) for c in columns
            ),
        )
    )
    names = sql.SQL(", ").join(sql.Identifier(c.name) for c in columns)
    converters = [c.convert for c in columns]
    result = source.execute(f"SELECT * FROM {_quoted(schema)}.{_quoted(table)}")
    copied = 0
    copy_sql = sql.SQL("COPY {}.{} ({}) FROM STDIN").format(
        sql.Identifier(staging), sql.Identifier(table), names
    )
    with target.cursor().copy(copy_sql) as copy:
        while batch := result.fetchmany(BATCH_ROWS):
            for row in batch:
                copy.write_row(
                    [
                        value if convert is None else convert(value)
                        for value, convert in zip(row, converters, strict=True)
                    ]
                )
            copied += len(batch)
    return copied


def load_mart(
    duckdb_path: Path,
    database_url: str,
    release: str,
    schemas: Sequence[str] = SCHEMAS,
) -> LoadResult:
    """Replace ``schemas`` in PostgreSQL with the tables of the DuckDB file, atomically."""
    rows: dict[str, int] = {}
    with (
        duckdb.connect(str(duckdb_path), read_only=True) as source,
        psycopg.connect(database_url) as target,
    ):
        present = [schema for schema in schemas if _tables(source, schema)]
        for schema in present:
            staging = f"{schema}__loading"
            target.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(staging))
            )
            target.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(staging)))
            for table in _tables(source, schema):
                rows[f"{schema}.{table}"] = _copy_table(source, target, schema, staging, table)
        for schema in present:
            staging = f"{schema}__loading"
            target.execute(
                sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
            )
            target.execute(
                sql.SQL("ALTER SCHEMA {} RENAME TO {}").format(
                    sql.Identifier(staging), sql.Identifier(schema)
                )
            )
            target.execute(
                sql.SQL("COMMENT ON SCHEMA {} IS {}").format(
                    sql.Identifier(schema), sql.Literal(release)
                )
            )
        # psycopg commits when the ``with`` block ends without an error.
    return LoadResult(release, rows)


def loaded_release(database_url: str, schema: str = SCHEMAS[0]) -> str | None:
    """The data release loaded into PostgreSQL, or None if the mart has not been loaded."""
    with psycopg.connect(database_url) as con:
        row = con.execute(
            "SELECT obj_description(oid, 'pg_namespace') FROM pg_namespace WHERE nspname = %s",
            (schema,),
        ).fetchone()
    return row[0] if row else None
