"""PostgreSQL store for saved charts and dashboards (ADR-024).

Like :mod:`ihub.workspace.sqlite_store`, each record is one JSON document (``jsonb`` here,
so it can also be queried in the database), in the ``workspace`` schema.
"""

from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from psycopg.types.json import Jsonb
from psycopg_pool import ConnectionPool

from ihub.db.postgres import checked_schema, ensure_schema, transaction
from ihub.workspace.documents import to_document
from ihub.workspace.models import Chart, Dashboard, DashboardItem, NativeFilter

_SCHEMA = """
CREATE TABLE IF NOT EXISTS charts (chart_id text PRIMARY KEY, doc jsonb NOT NULL);
CREATE TABLE IF NOT EXISTS dashboards (dashboard_id text PRIMARY KEY, doc jsonb NOT NULL);
"""


def _document(record: Chart | Dashboard) -> Jsonb:
    # The same document as the SQLite store keeps (ihub.workspace.documents).
    return Jsonb(json.loads(to_document(record)))


def _times(data: dict[str, Any]) -> dict[str, Any]:
    data["created_at"] = datetime.fromisoformat(data["created_at"])
    data["updated_at"] = datetime.fromisoformat(data["updated_at"])
    return data


class PostgresChartRepository:
    """Saved charts in the ``charts`` table."""

    def __init__(self, pool: ConnectionPool, schema: str) -> None:
        self._pool = pool
        self._schema = schema

    def get(self, chart_id: str) -> Chart | None:
        with transaction(self._pool, self._schema) as con:
            row = con.execute("SELECT doc FROM charts WHERE chart_id = %s", (chart_id,)).fetchone()
        return Chart(**_times(row["doc"])) if row else None  # type: ignore[index]

    def list_all(self) -> list[Chart]:
        with transaction(self._pool, self._schema) as con:
            rows = con.execute("SELECT doc FROM charts").fetchall()
        return [Chart(**_times(row["doc"])) for row in rows]  # type: ignore[index]

    def save(self, chart: Chart) -> None:
        with transaction(self._pool, self._schema) as con:
            con.execute(
                "INSERT INTO charts (chart_id, doc) VALUES (%s, %s) "
                "ON CONFLICT (chart_id) DO UPDATE SET doc = excluded.doc",
                (chart.chart_id, _document(chart)),
            )

    def delete(self, chart_id: str) -> None:
        with transaction(self._pool, self._schema) as con:
            con.execute("DELETE FROM charts WHERE chart_id = %s", (chart_id,))


class PostgresDashboardRepository:
    """Dashboards in the ``dashboards`` table."""

    def __init__(self, pool: ConnectionPool, schema: str) -> None:
        self._pool = pool
        self._schema = schema

    @staticmethod
    def _dashboard(data: dict[str, Any]) -> Dashboard:
        data = _times(data)
        data["items"] = tuple(DashboardItem(**item) for item in data.get("items", []))
        data["filters"] = tuple(NativeFilter(**flt) for flt in data.get("filters", []))
        data["favourited_by"] = frozenset(data.get("favourited_by", []))
        return Dashboard(**data)

    def get(self, dashboard_id: str) -> Dashboard | None:
        with transaction(self._pool, self._schema) as con:
            row = con.execute(
                "SELECT doc FROM dashboards WHERE dashboard_id = %s", (dashboard_id,)
            ).fetchone()
        return self._dashboard(row["doc"]) if row else None  # type: ignore[index]

    def list_all(self) -> list[Dashboard]:
        with transaction(self._pool, self._schema) as con:
            rows = con.execute("SELECT doc FROM dashboards").fetchall()
        return [self._dashboard(row["doc"]) for row in rows]  # type: ignore[index]

    def save(self, dashboard: Dashboard) -> None:
        with transaction(self._pool, self._schema) as con:
            con.execute(
                "INSERT INTO dashboards (dashboard_id, doc) VALUES (%s, %s) "
                "ON CONFLICT (dashboard_id) DO UPDATE SET doc = excluded.doc",
                (dashboard.dashboard_id, _document(dashboard)),
            )

    def delete(self, dashboard_id: str) -> None:
        with transaction(self._pool, self._schema) as con:
            con.execute("DELETE FROM dashboards WHERE dashboard_id = %s", (dashboard_id,))


class PostgresWorkspaceStore:
    """Saved charts and dashboards in one PostgreSQL schema (``workspace`` by default)."""

    def __init__(self, pool: ConnectionPool, schema: str = "workspace") -> None:
        schema = checked_schema(schema)
        ensure_schema(pool, schema, _SCHEMA)
        self._charts = PostgresChartRepository(pool, schema)
        self._dashboards = PostgresDashboardRepository(pool, schema)

    @property
    def charts(self) -> PostgresChartRepository:
        return self._charts

    @property
    def dashboards(self) -> PostgresDashboardRepository:
        return self._dashboards
