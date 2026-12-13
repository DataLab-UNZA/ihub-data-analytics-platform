"""The data refresh and the PostgreSQL copy of the research mart (ihub.warehouse, ADR-024).

GitHub is replaced by an ``httpx.MockTransport``; the DuckDB files are the tiny test mart.
The loading tests need ``IHUB_TEST_DATABASE_URL`` (CI provides a PostgreSQL service).
"""

from __future__ import annotations

import hashlib
import shutil
from pathlib import Path

import duckdb
import httpx
import psycopg
import pytest

from ihub.warehouse import refresh as refresh_module
from ihub.warehouse.load import column_for, load_mart, loaded_release
from ihub.warehouse.refresh import RefreshError, installed_release, newest_release, refresh
from tests.conftest import build_mart_db
from tests.store_backends import database_url_for_tests

URL = database_url_for_tests()
needs_postgres = pytest.mark.skipif(URL is None, reason="IHUB_TEST_DATABASE_URL is not set")


class FakeGitHub:
    """Serves a releases list and the files behind it, honouring Range requests."""

    def __init__(self) -> None:
        self.releases: list[dict] = []
        self.files: dict[str, bytes] = {}
        self.downloads: list[str | None] = []

    def publish(self, tag: str, content: bytes, *, digest: str | None = "auto") -> None:
        url = f"https://github.com/o/r/releases/download/{tag}/ihub.duckdb"
        self.files[url] = content
        if digest == "auto":
            digest = "sha256:" + hashlib.sha256(content).hexdigest()
        asset = {"name": "ihub.duckdb", "browser_download_url": url}
        if digest is not None:
            asset["digest"] = digest
        created = f"2026-12-{len(self.releases) + 1:02d}T02:00:00Z"
        self.releases.append({"tag_name": tag, "created_at": created, "assets": [asset]})

    def handler(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "api.github.com":
            return httpx.Response(200, json=self.releases)
        content = self.files[str(request.url)]
        wanted = request.headers.get("Range")
        self.downloads.append(wanted)
        if wanted:
            start = int(wanted.removeprefix("bytes=").rstrip("-"))
            if start >= len(content):
                return httpx.Response(416)
            return httpx.Response(206, content=content[start:])
        return httpx.Response(200, content=content)

    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self.handler))


@pytest.fixture(scope="module")
def mart_bytes(tmp_path_factory: pytest.TempPathFactory) -> bytes:
    return build_mart_db(tmp_path_factory.mktemp("release") / "ihub.duckdb").read_bytes()


@pytest.fixture
def github() -> FakeGitHub:
    return FakeGitHub()


def test_the_newest_data_release_with_the_file_is_chosen(github: FakeGitHub) -> None:
    github.publish("data-2026-11-30", b"old")
    github.publish("data-2026-12-07", b"new")
    github.releases.append({"tag_name": "v1.0", "created_at": "2026-12-31T00:00:00Z", "assets": []})
    github.releases.append(
        {"tag_name": "data-2026-12-14", "created_at": "2026-12-30T00:00:00Z", "assets": []}
    )
    release = newest_release(github.client())
    assert release is not None and release.tag == "data-2026-12-07"
    assert release.sha256 == hashlib.sha256(b"new").hexdigest()


def test_no_release_keeps_the_current_data(tmp_path: Path, github: FakeGitHub) -> None:
    result = refresh(tmp_path / "ihub.duckdb", None, github.client())
    assert result.release is None and not result.downloaded


def test_a_checked_release_is_installed_once(
    tmp_path: Path, github: FakeGitHub, mart_bytes: bytes
) -> None:
    target = tmp_path / "ihub.duckdb"
    github.publish("data-2026-12-07", mart_bytes)
    first = refresh(target, None, github.client())
    assert first.downloaded and target.read_bytes() == mart_bytes
    assert installed_release(target) == "data-2026-12-07"
    second = refresh(target, None, github.client())
    assert not second.downloaded and len(github.downloads) == 1


def test_the_old_file_is_kept_as_previous(
    tmp_path: Path, github: FakeGitHub, mart_bytes: bytes
) -> None:
    target = tmp_path / "ihub.duckdb"
    github.publish("data-2026-12-07", mart_bytes)
    refresh(target, None, github.client())
    newer = tmp_path / "newer.duckdb"
    shutil.copy(target, newer)
    with duckdb.connect(str(newer)) as con:
        con.execute("CREATE TABLE marts.extra AS SELECT 1 AS x")
    github.publish("data-2026-12-14", newer.read_bytes())
    assert refresh(target, None, github.client()).downloaded
    assert (tmp_path / "ihub.duckdb.previous").read_bytes() == mart_bytes
    assert installed_release(target) == "data-2026-12-14"


def test_a_download_that_does_not_match_its_digest_is_refused(
    tmp_path: Path, github: FakeGitHub, mart_bytes: bytes
) -> None:
    target = tmp_path / "ihub.duckdb"
    target.write_bytes(b"current")
    github.publish("data-2026-12-07", mart_bytes, digest="sha256:" + "0" * 64)
    with pytest.raises(RefreshError, match="SHA-256"):
        refresh(target, None, github.client())
    assert target.read_bytes() == b"current"
    assert not list(tmp_path.glob("*.part"))


def test_data_the_app_cannot_read_is_refused(tmp_path: Path, github: FakeGitHub) -> None:
    target = tmp_path / "ihub.duckdb"
    github.publish("data-2026-12-07", b"not a database", digest=None)
    with pytest.raises(RefreshError, match="cannot read"):
        refresh(target, None, github.client())
    assert not target.exists() and installed_release(target) is None


def test_an_interrupted_download_resumes(
    tmp_path: Path, github: FakeGitHub, mart_bytes: bytes
) -> None:
    target = tmp_path / "ihub.duckdb"
    github.publish("data-2026-12-07", mart_bytes)
    (tmp_path / "ihub.duckdb.data-2026-12-07.part").write_bytes(mart_bytes[:1000])
    (tmp_path / "ihub.duckdb.data-2026-11-30.part").write_bytes(b"stale")
    refresh(target, None, github.client())
    assert github.downloads == ["bytes=1000-"]
    assert target.read_bytes() == mart_bytes
    assert not (tmp_path / "ihub.duckdb.data-2026-11-30.part").exists()


def test_two_refreshes_cannot_overlap(tmp_path: Path, github: FakeGitHub) -> None:
    with refresh_module._lock(tmp_path), pytest.raises(RefreshError, match="still running"):
        refresh(tmp_path / "ihub.duckdb", None, github.client())


@pytest.mark.parametrize(
    ("duckdb_type", "pg_type"),
    [
        ("VARCHAR", "text"),
        ("BIGINT", "bigint"),
        ("HUGEINT", "numeric"),
        ("DOUBLE", "double precision"),
        ("DECIMAL(18,3)", "numeric(18,3)"),
        ("TIMESTAMP WITH TIME ZONE", "timestamptz"),
        ("VARCHAR[]", "jsonb"),
        ("STRUCT(a INTEGER)", "jsonb"),
        ("ENUM('a', 'b')", "text"),
    ],
)
def test_duckdb_types_map_to_postgres_types(duckdb_type: str, pg_type: str) -> None:
    assert column_for("c", duckdb_type).pg_type == pg_type


@needs_postgres
def test_the_mart_is_copied_into_postgres_with_the_same_rows(tmp_path: Path) -> None:
    assert URL is not None
    db = build_mart_db(tmp_path / "ihub.duckdb")
    with duckdb.connect(str(db)) as con:
        con.execute("CREATE SCHEMA IF NOT EXISTS meta")
        con.execute("CREATE TABLE meta.runs AS SELECT 'ok' AS status, ['a', 'b'] AS tags")
        expected = {
            f"{schema}.{table}": con.execute(
                f'SELECT count(*) FROM "{schema}"."{table}"'
            ).fetchone()[0]
            for schema, table in con.execute(
                "SELECT table_schema, table_name FROM information_schema.tables "
                "WHERE table_schema IN ('marts', 'meta')"
            ).fetchall()
        }
    result = load_mart(db, URL, "data-2026-12-07")
    assert result.rows == expected and result.total_rows > 0
    assert loaded_release(URL) == "data-2026-12-07"
    with psycopg.connect(URL) as con:
        publications = con.execute("SELECT count(*) FROM marts.fact_publication").fetchone()[0]
        tags = con.execute("SELECT tags FROM meta.runs").fetchone()[0]
        leftovers = con.execute(
            "SELECT count(*) FROM pg_namespace WHERE nspname LIKE '%%__loading'"
        ).fetchone()[0]
    assert publications == expected["marts.fact_publication"]
    assert tags == ["a", "b"] and leftovers == 0


@needs_postgres
def test_a_refresh_loads_postgres_once_per_release(
    tmp_path: Path, github: FakeGitHub, mart_bytes: bytes
) -> None:
    assert URL is not None
    github.publish("data-2026-12-21", mart_bytes)
    target = tmp_path / "ihub.duckdb"
    first = refresh(target, URL, github.client())
    assert first.loaded is not None and loaded_release(URL) == "data-2026-12-21"
    again = refresh(target, URL, github.client())
    assert again.loaded is None and not again.downloaded
