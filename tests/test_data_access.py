"""The app reads the research data and can do nothing else with it (ADR-032, M6).

- Every ``duckdb.connect`` in the app is read-only, except in the pipeline's own loaders
  (:data:`WRITERS`), which the API never imports.
- The mart's connection refuses writes, files, the network, extensions and setting changes,
  so even injected SQL could not change the data or read anything else on the server.
"""

from __future__ import annotations

import ast
from pathlib import Path

import duckdb
import pytest

from ihub.mart._duckdb import connect
from ihub.mart._sql import compose, number, placeholders
from ihub.mart.status import last_pipeline_run

SRC = Path(__file__).resolve().parents[1] / "src" / "ihub"
WRITERS = frozenset({"ingest/raw.py", "ingest/__main__.py"})
"""The pipeline's loaders, which build the data file; they run in GitHub Actions only."""


def _connect_calls(path: Path) -> list[ast.Call]:
    tree = ast.parse(path.read_text(), filename=str(path))
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "connect"
        and isinstance(node.func.value, ast.Name)
        and node.func.value.id == "duckdb"
    ]


def _read_only(call: ast.Call) -> bool:
    return any(
        kw.arg == "read_only" and isinstance(kw.value, ast.Constant) and kw.value.value is True
        for kw in call.keywords
    )


def _in_memory_locked_down(call: ast.Call) -> bool:
    """``duckdb.connect(":memory:", config=...LOCKED_DOWN...)``: no file, no file access.

    DuckDB cannot open an in-memory database read-only; the student and Moodle tables of the
    chart builder (ADR-037) are loaded into one, with every setting that reaches files or the
    network switched off and locked (checked by the test below).
    """
    first = call.args[0] if call.args else None
    in_memory = isinstance(first, ast.Constant) and first.value == ":memory:"
    locked = any(
        kw.arg == "config" and "LOCKED_DOWN" in ast.unparse(kw.value) for kw in call.keywords
    )
    return in_memory and locked


def test_every_duckdb_connection_in_the_app_is_read_only() -> None:
    found = 0
    for path in sorted(SRC.rglob("*.py")):
        relative = path.relative_to(SRC).as_posix()
        for call in _connect_calls(path):
            found += 1
            if relative not in WRITERS:
                assert _read_only(call) or _in_memory_locked_down(call), (
                    f"{relative}:{call.lineno} opens DuckDB for writing"
                )
    assert found >= len(WRITERS) + 1


@pytest.mark.parametrize(
    "statement",
    [
        "COPY (SELECT 1) TO '{dir}/leak.csv'",
        "SELECT * FROM read_csv('{dir}/secret.csv')",
        "ATTACH '{dir}/other.duckdb'",
        "SET enable_external_access = true",
        "INSTALL httpfs",
    ],
)
def test_the_in_memory_tables_cannot_reach_files(tmp_path: Path, statement: str) -> None:
    from ihub.mart.memory_tables import Table, build_database

    (tmp_path / "secret.csv").write_text("a\n1\n")
    con = build_database([Table("t", (("a", "INTEGER"),), [(1,)])])
    with pytest.raises(duckdb.Error):
        con.execute(statement.format(dir=tmp_path))
    assert not (tmp_path / "leak.csv").exists()
    assert not (tmp_path / "other.duckdb").exists()


def test_the_api_never_imports_the_pipeline_loaders() -> None:
    for path in sorted((SRC / "api").rglob("*.py")) + sorted((SRC / "mart").rglob("*.py")):
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not node.module.startswith("ihub.ingest"), path


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE marts.stolen (i int)",
        "DELETE FROM marts.fact_publication",
        "COPY (SELECT 1) TO 'leak.csv'",
        "SELECT * FROM read_csv('/etc/passwd')",
        "ATTACH 'other.duckdb'",
        "INSTALL httpfs",
        "SET enable_external_access = true",
    ],
)
def test_the_mart_connection_refuses_anything_but_reading_it(
    insights_db: Path, statement: str
) -> None:
    with connect(insights_db) as con, pytest.raises(duckdb.Error):
        con.execute(statement)


def test_the_mart_connection_still_reads_and_keeps_temporary_tables(insights_db: Path) -> None:
    with connect(insights_db) as con:
        con.execute("CREATE TEMP TABLE scratch (i int)")
        con.execute("INSERT INTO scratch VALUES (1)")
        assert con.execute("SELECT count(*) FROM scratch").fetchone() == (1,)
        assert con.execute("SELECT count(*) > 0 FROM marts.fact_publication").fetchone() == (True,)


def test_the_status_check_uses_the_same_connection(tmp_path: Path) -> None:
    assert last_pipeline_run(tmp_path / "missing.duckdb") is None
    empty = tmp_path / "empty.duckdb"
    duckdb.connect(str(empty)).close()
    assert last_pipeline_run(empty) is None


def test_no_sql_injection_rule_is_switched_off_for_the_mart() -> None:
    pyproject = (SRC.parents[1] / "pyproject.toml").read_text()
    assert not [
        line for line in pyproject.splitlines() if "src/ihub/mart" in line and "S608" in line
    ]
    for path in sorted((SRC / "mart").rglob("*.py")):
        assert "noqa: S608" not in path.read_text(), path


def test_sql_pieces_are_digits_or_placeholders_only() -> None:
    assert placeholders(3) == "?, ?, ?"
    assert number(42) == "42"
    assert compose("SELECT {x} FROM t", x="a") == "SELECT a FROM t"
    with pytest.raises(ValueError, match="at least one"):
        placeholders(0)
