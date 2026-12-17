"""The ``python -m ihub.warehouse`` entry point: its exit status for each outcome.

``refresh`` is replaced, so these tests reach neither GitHub nor PostgreSQL.
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import httpx
import psycopg
import pytest

import ihub.warehouse.__main__ as warehouse_main
from ihub.warehouse.refresh import RefreshError


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[Path, str]]:
    """Fake settings and record each call to ``refresh``."""
    recorded: list[tuple[Path, str]] = []
    settings = SimpleNamespace(ihub_duckdb_path=Path("ihub.duckdb"))
    monkeypatch.setattr(warehouse_main, "get_settings", lambda: settings)
    monkeypatch.setattr(warehouse_main, "database_url", lambda _: "postgresql://test")

    def fake_refresh(path: Path, url: str, client: httpx.Client) -> None:
        recorded.append((path, url))

    monkeypatch.setattr(warehouse_main, "refresh", fake_refresh)
    return recorded


def _raise(exc: Exception):
    def fake_refresh(*_args: object) -> None:
        raise exc

    return fake_refresh


def test_success_exits_zero(calls: list[tuple[Path, str]]) -> None:
    assert warehouse_main.main() == 0
    assert calls == [(Path("ihub.duckdb"), "postgresql://test")]


def test_refused_release_exits_one(
    calls: list[tuple[Path, str]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    monkeypatch.setattr(warehouse_main, "refresh", _raise(RefreshError("checksum differs")))
    assert warehouse_main.main() == 1
    assert "checksum differs" in caplog.text


@pytest.mark.parametrize(
    "error",
    [
        httpx.ConnectError("no route to GitHub"),
        psycopg.OperationalError("PostgreSQL is down"),
        OSError("disk full"),
    ],
)
def test_unreachable_service_exits_two(
    calls: list[tuple[Path, str]],
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    error: Exception,
) -> None:
    monkeypatch.setattr(warehouse_main, "refresh", _raise(error))
    assert warehouse_main.main() == 2
    assert "data refresh failed" in caplog.text
