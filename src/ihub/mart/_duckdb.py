"""The read-only DuckDB access shared by the query modules of ``ihub.mart``.

Every query function opens its own read-only connection through :func:`fetch`, so pages can
call them freely, and a missing database or mart table becomes :class:`MartUnavailableError`
instead of a DuckDB error the page would have to know about.

The connection is locked down (ADR-032): read-only, with no access to files or the network
beyond the database itself, no extensions installed or loaded on demand, and settings that
SQL cannot change. Even a query that somehow carried injected SQL could neither write to the
data nor read anything else on the server.
"""

from __future__ import annotations

from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import MappingProxyType
from typing import Any, LiteralString

import duckdb

LOCKED_DOWN: Mapping[str, Any] = MappingProxyType(
    {
        "enable_external_access": False,
        "autoinstall_known_extensions": False,
        "autoload_known_extensions": False,
        "lock_configuration": True,
    }
)
"""DuckDB settings for every connection the app opens to the research data."""


class MartUnavailableError(Exception):
    """The research mart has not been built yet (no database file, or no mart tables)."""


@contextmanager
def connect(db_path: Path) -> Iterator[duckdb.DuckDBPyConnection]:
    """Open the database read-only, or raise ``MartUnavailableError`` if it is not there."""
    if not Path(db_path).exists():
        raise MartUnavailableError(f"No database at {db_path}")
    try:
        con = duckdb.connect(str(db_path), read_only=True, config=dict(LOCKED_DOWN))
    except duckdb.Error as exc:
        raise MartUnavailableError(f"Cannot open the database at {db_path}") from exc
    try:
        yield con
    except duckdb.CatalogException as exc:
        raise MartUnavailableError("The research mart has not been built yet") from exc
    finally:
        con.close()


def fetch(db_path: Path, sql: LiteralString, params: Sequence[Any] = ()) -> list[tuple[Any, ...]]:
    """Run one parameterised query and return every row.

    ``sql`` must be written in the code (``LiteralString``, see :mod:`ihub.mart._sql`); every
    value from a request goes in ``params``.
    """
    with connect(db_path) as con:
        return con.execute(sql, list(params)).fetchall()
