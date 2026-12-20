"""Explore API: datasets, column values, queries, samples and CSV (ihub.mart.explore).

Thin controllers: each route validates its body with pydantic and calls ``ihub.mart``.
Reading needs ``research:read``; downloading CSV needs ``research:export`` (ADR-010).
Datasets from other modules (student records, Moodle activity) also need their own
permission, checked per request through :class:`ihub.auth.api.DataAccess` (ADR-037).
"""

from __future__ import annotations

import csv
import io
from collections.abc import Callable, Sequence
from dataclasses import asdict
from pathlib import Path
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field

import ihub.learning.explore
import ihub.students.explore  # noqa: F401 - registers the student dataset with Explore
from ihub.auth.api import OPEN_ACCESS, DataAccess
from ihub.mart import explore, explore_guides

#: The modules Explore can draw from, in display order: key -> (label, where the data comes from).
MODULES: dict[str, tuple[str, str]] = {
    "research": ("Research", "OpenAlex, ORCID, the repository and UNZA journals"),
    "students": ("Students", "The anonymised student records extract"),
    "learning": ("Learning (Moodle)", "Moodle course activity logs"),
}
_ = ihub.learning.explore  # registers the Moodle dataset with Explore

Aggregate = Literal["COUNT", "COUNT_DISTINCT", "SUM", "AVG", "MIN", "MAX"]
Operator = Literal[
    "==", "!=", ">", "<", ">=", "<=", "IN", "NOT IN", "IS NULL", "IS NOT NULL", "CONTAINS"
]


class AdhocMetricIn(BaseModel):
    aggregate: Aggregate
    column: str = Field(max_length=64)


class FilterIn(BaseModel):
    column: str = Field(max_length=64)
    op: Operator
    value: Any = None


class QueryIn(BaseModel):
    dataset: str = Field(max_length=64)
    metrics: list[str | AdhocMetricIn] = Field(default_factory=list, max_length=10)
    groupby: list[str] = Field(default_factory=list, max_length=5)
    filters: list[FilterIn] = Field(default_factory=list, max_length=20)
    year_from: int | None = Field(default=None, ge=1800, le=2200)
    year_to: int | None = Field(default=None, ge=1800, le=2200)
    order_by: str | None = Field(default=None, max_length=8)
    order_desc: bool = True
    row_limit: int = Field(default=1000, ge=1, le=explore.MAX_ROWS)
    series_limit: int | None = Field(default=None, ge=1, le=100)
    transform: Literal["rolling3", "yoy", "cumulative_share"] | None = None

    def spec(self) -> explore.QuerySpec:
        return explore.QuerySpec(
            dataset=self.dataset,
            metrics=[
                explore.AdhocMetric(m.aggregate, m.column) if isinstance(m, AdhocMetricIn) else m
                for m in self.metrics
            ],
            groupby=self.groupby,
            filters=[explore.Filter(f.column, f.op, f.value) for f in self.filters],
            year_from=self.year_from,
            year_to=self.year_to,
            order_by=self.order_by,
            order_desc=self.order_desc,
            row_limit=self.row_limit,
            series_limit=self.series_limit,
            transform=self.transform,
        )


def _result(result: explore.QueryResult) -> dict[str, Any]:
    return {
        "columns": [asdict(column) for column in result.columns],
        "rows": result.rows,
        "row_count": result.row_count,
        "truncated": result.truncated,
        "duration_ms": result.duration_ms,
        "sql": result.sql,
        "params": [str(p) if not isinstance(p, int | float | bool) else p for p in result.params],
        "suppressed": result.extra.get("suppressed", 0),
    }


def _describe(ds: explore.Dataset) -> dict[str, Any]:
    return {
        "name": ds.name,
        "label": ds.label,
        "description": ds.description,
        "time_column": ds.time_column,
        "module": ds.module,
        "sensitive": ds.sensitive,
        "columns": [
            {k: v for k, v in asdict(column).items() if k != "expr"} for column in ds.columns
        ],
        "metrics": [
            {k: v for k, v in asdict(metric).items() if k != "expr"} for metric in ds.metrics
        ],
    }


def _has_data(ds: explore.Dataset, sources: dict[str, explore.Connector]) -> bool:
    """Whether a dataset has rows to query (the mart always; a module once its data is loaded)."""
    if ds.source == explore.MART:
        return True
    connector = sources.get(ds.source)
    return connector is not None and connector() is not None


def _allowed(name: str, who: DataAccess) -> explore.Dataset:
    """The dataset, after checking the caller may read it (400 unknown, 403 not allowed)."""
    ds = explore.dataset(name)
    who.check(ds.permission)
    return ds


def _modules(who: DataAccess, sources: dict[str, explore.Connector]) -> list[dict[str, Any]]:
    """Each module with datasets: whether this caller may open it and whether it has data."""
    found = explore.all_datasets()
    out: list[dict[str, Any]] = []
    for key, (label, origin) in MODULES.items():
        members = [ds for ds in found if ds.module == key]
        if not members:
            continue
        open_ = all(who.allows(ds.permission) for ds in members)
        out.append(
            {
                "key": key,
                "label": label,
                "source": origin,
                "allowed": open_,
                "available": open_ and all(_has_data(ds, sources) for ds in members),
                "datasets": [ds.name for ds in members],
            }
        )
    return out


def build_explore_router(
    database_path: Callable[[], Path],
    *,
    read: Sequence[Any] = (),
    export: Sequence[Any] = (),
    query: Sequence[Any] = (),
    unit_tables: explore.TablesProvider | None = None,
    connectors: dict[str, explore.Connector] | None = None,
    access: Callable[..., DataAccess] | None = None,
) -> APIRouter:
    """Create the router.

    ``read`` guards every route, ``export`` the CSV download and ``query`` the routes that
    run a query (the app passes the rate limits there, ADR-030). ``unit_tables`` fills the
    school datasets (``explore.TEMP_TABLES``). ``connectors`` give the in-memory data of the
    other modules by source name, and ``access`` the caller's per-dataset permissions
    (everything is allowed without it, as when sign-in is off).
    """
    router = APIRouter(prefix="/api/explore", tags=["explore"], dependencies=list(read))
    sources = connectors or {}
    caller = Depends(access or (lambda: OPEN_ACCESS))

    @router.get("/guides")
    def guides() -> list[dict[str, Any]]:
        """The ready-made charts, by theme, with plain-language explanations."""
        return explore_guides.catalogue()

    @router.get("/datasets")
    def datasets(who: DataAccess = caller) -> list[dict[str, Any]]:
        """The datasets this caller may read, with columns and metrics (research first)."""
        return [_describe(ds) for ds in explore.all_datasets() if who.allows(ds.permission)]

    @router.get("/modules")
    def modules(who: DataAccess = caller) -> list[dict[str, Any]]:
        """The modules of "Build your own chart": open to this caller, with data or not."""
        return _modules(who, sources)

    @router.get("/datasets/{name}/values/{column}")
    def values(
        name: str,
        column: str,
        q: Annotated[str, Query(max_length=100)] = "",
        who: DataAccess = caller,
    ) -> list[Any]:
        """The most common values of a column, for filter pickers."""
        _allowed(name, who)
        return explore.column_values(
            database_path(), name, column, q, unit_tables, connectors=sources
        )

    @router.post("/query", dependencies=list(query))
    def run_query(body: QueryIn, who: DataAccess = caller) -> dict[str, Any]:
        """Run a chart query: metrics by group-by columns under filters."""
        _allowed(body.dataset, who)
        return _result(explore.run_query(database_path(), body.spec(), unit_tables, sources))

    @router.post("/samples", dependencies=list(query))
    def samples(body: QueryIn, who: DataAccess = caller) -> dict[str, Any]:
        """Up to 100 raw rows of the dataset under the same filters (not for people data)."""
        _allowed(body.dataset, who)
        return _result(explore.samples(database_path(), body.spec(), unit_tables, sources))

    @router.post("/query.csv", dependencies=list(export))
    def query_csv(body: QueryIn, who: DataAccess = caller) -> Response:
        """The query result as CSV (needs research:export)."""
        _allowed(body.dataset, who)
        result = explore.run_query(database_path(), body.spec(), unit_tables, sources)
        out = io.StringIO()
        writer = csv.writer(out)
        writer.writerow([column.label for column in result.columns])
        for row in result.rows:
            writer.writerow([_csv_safe(value) for value in row])
        return Response(
            out.getvalue(),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": 'attachment; filename="ihub-chart-data.csv"'},
        )

    return router


def _csv_safe(value: Any) -> Any:
    """Stop spreadsheet formula injection: text starting with = + - @ is prefixed with '."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + value
    return value
