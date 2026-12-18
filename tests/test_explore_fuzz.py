"""Property tests: no text from a request ever becomes SQL in Explore (ADR-032, M6).

Explore turns a request (dataset, metrics, group-by columns, filters, ordering) into SQL.
Hypothesis sends it valid names mixed with hostile ones, each carrying a marker, and checks:

- every request is either refused with ``ValueError`` (a 400) or built;
- a built query never contains the marker: names are only ever looked up in the catalogue,
  and every value the person typed goes to DuckDB as a bound parameter;
- run against the research data, hostile values match nothing and change nothing.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import duckdb
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from ihub.mart import explore
from ihub.mart.explore import AdhocMetric, Filter, QuerySpec, build_query, run_query

MARKER = "zq9MARKER"
HOSTILE = [
    f"x'; DROP TABLE marts.fact_publication; -- {MARKER}",
    f'" OR 1=1 -- {MARKER}',
    f"{MARKER}) UNION SELECT * FROM duckdb_settings() --",
    f"{MARKER}/* */;ATTACH '/tmp/x.db'",
    f"\\'{MARKER}\x00",
    f"%_{MARKER}",
]
NAMES = sorted(explore.DATASETS)


def _mostly(valid: st.SearchStrategy[Any]) -> st.SearchStrategy[Any]:
    """Valid names nine times in ten, so most requests are built and their values tested."""
    return st.integers(0, 9).flatmap(lambda n: valid if n else _hostile())


def _hostile() -> st.SearchStrategy[str]:
    return st.one_of(
        st.sampled_from(HOSTILE), st.text(min_size=1, max_size=20).map(lambda t: t + MARKER)
    )


@st.composite
def specs(draw: st.DrawFn) -> QuerySpec:
    """A request: catalogue names most of the time, hostile text the rest."""
    ds = explore.DATASETS[draw(st.sampled_from(NAMES))]
    columns = [c.name for c in ds.columns]
    column = _mostly(st.sampled_from(columns))
    metric: st.SearchStrategy[Any] = _mostly(
        st.one_of(
            st.sampled_from([m.name for m in ds.metrics]),
            st.builds(
                AdhocMetric,
                aggregate=_mostly(st.sampled_from(["COUNT", "COUNT_DISTINCT", "MIN", "MAX"])),
                column=column,
            ),
        )
    )
    value = st.one_of(_hostile(), _hostile(), st.integers(1990, 2030), st.booleans())
    flt = st.builds(
        Filter,
        column=column,
        op=_mostly(st.sampled_from(sorted(explore.OPERATORS))),
        value=st.one_of(value, st.lists(value, min_size=1, max_size=3)),
    )
    return QuerySpec(
        dataset=ds.name if draw(st.integers(0, 9)) else draw(_hostile()),
        metrics=draw(st.lists(metric, min_size=1, max_size=2)),
        groupby=draw(st.lists(column, max_size=2, unique=True)),
        filters=draw(st.lists(flt, max_size=2)),
        year_from=draw(st.one_of(st.none(), st.integers(1900, 2100))) if ds.time_column else None,
        order_by=draw(_mostly(st.one_of(st.none(), st.just("m0")))),
        series_limit=draw(st.one_of(st.none(), st.integers(1, 5))),
    )


@settings(max_examples=400, deadline=None)
@given(specs())
def test_request_text_never_becomes_sql(spec: QuerySpec) -> None:
    try:
        sql, params, _ = build_query(spec)
    except ValueError:
        return
    assert MARKER not in sql
    # IS NULL and IS NOT NULL take no value; every other filter's value must be bound.
    typed = [f.value for f in spec.filters if "NULL" not in f.op.upper()]
    flat = [v for item in typed for v in (item if isinstance(item, list) else [item])]
    for value in flat:
        if isinstance(value, str) and MARKER in value:
            assert any(MARKER in str(p) for p in params), (value, params)


@settings(
    max_examples=60, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture]
)
@given(value=st.sampled_from(HOSTILE), op=st.sampled_from(["==", "CONTAINS", "IN", "!="]))
def test_hostile_values_are_only_data(insights_db: Path, value: str, op: str) -> None:
    spec = QuerySpec(
        dataset="publications",
        metrics=["count"],
        groupby=["year"],
        filters=[Filter("venue", op, [value] if op == "IN" else value)],
    )
    before = _publications(insights_db)
    result = run_query(insights_db, spec)
    if op != "!=":
        assert result.rows == []
    assert _publications(insights_db) == before


def _publications(db: Path) -> int:
    with duckdb.connect(str(db), read_only=True) as con:
        row = con.execute("SELECT count(*) FROM marts.fact_publication").fetchone()
    assert row is not None
    return int(row[0])


def test_the_fuzzed_catalogue_still_builds_valid_queries() -> None:
    """A sanity check that the strategy reaches the success path, not only refusals."""
    sql, params, _ = build_query(
        QuerySpec("publications", metrics=["count"], filters=[Filter("venue", "==", HOSTILE[0])])
    )
    assert MARKER not in sql
    assert HOSTILE[0] in params


@pytest.mark.parametrize("name", HOSTILE)
def test_hostile_dataset_names_are_refused(name: str) -> None:
    with pytest.raises(ValueError, match="Unknown dataset"):
        build_query(QuerySpec(name, metrics=["count"]))
