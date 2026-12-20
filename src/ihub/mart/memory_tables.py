"""In-memory DuckDB tables for Explore datasets that do not live in the research mart (ADR-037).

Student records and Moodle activity are read from private folders into Python objects
(ADR-022, ADR-036). :class:`MemoryTables` turns such records into one locked-down, in-memory
DuckDB database, rebuilt only when the source's version changes, so the Explore semantic
layer can query them like the mart. Nothing is written to disk.
"""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Any, LiteralString

import duckdb

from ihub.mart._duckdb import LOCKED_DOWN
from ihub.mart._sql import compose


@dataclass(frozen=True)
class Table:
    """One table to create: its name, its columns as (name, DuckDB type), and its rows."""

    name: LiteralString
    columns: tuple[tuple[LiteralString, LiteralString], ...]
    rows: Sequence[Sequence[Any]]


def build_database(tables: Sequence[Table]) -> duckdb.DuckDBPyConnection:
    """A locked-down in-memory database holding ``tables`` (values bound, never written as SQL)."""
    con = duckdb.connect(":memory:", config=dict(LOCKED_DOWN))
    for table in tables:
        definition = ", ".join(f"{name} {kind}" for name, kind in table.columns)
        con.execute(compose("CREATE TABLE {name} ({columns})", name=table.name, columns=definition))
        if not table.rows:
            continue
        # One list parameter per column, unnested together: one statement however many rows.
        selects = ", ".join(f"CAST(unnest(?) AS {kind})" for _, kind in table.columns)
        values = [[row[i] for row in table.rows] for i in range(len(table.columns))]
        con.execute(
            compose("INSERT INTO {name} SELECT {selects}", name=table.name, selects=selects), values
        )
    return con


class MemoryTables(ABC):
    """A source of in-memory tables, cached until :meth:`version` changes (Template Method)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._cached: tuple[Hashable, duckdb.DuckDBPyConnection | None] | None = None

    @abstractmethod
    def version(self) -> Hashable:
        """A value that changes whenever the underlying records change."""

    @abstractmethod
    def tables(self) -> Sequence[Table] | None:
        """The tables to load, or None when the source has no records."""

    def connection(self) -> duckdb.DuckDBPyConnection | None:
        """The cached database, rebuilt when the records change; None without records."""
        stamp = self.version()
        with self._lock:
            if self._cached is None or self._cached[0] != stamp:
                # The old database is not closed: a request may still hold a cursor on it.
                tables = self.tables()
                self._cached = (stamp, build_database(tables) if tables else None)
            return self._cached[1]

    def __call__(self) -> duckdb.DuckDBPyConnection | None:
        """So an instance is an ``explore.Connector``."""
        return self.connection()
