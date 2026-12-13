"""Installs the newest research data release on the server (ADR-024).

``python -m ihub.warehouse`` runs :func:`refresh`, weekly from a timer on the VM and once
after each deploy:

1. find the newest ``data-*`` release of the repository on GitHub;
2. if the server does not have it yet, download ``ihub.duckdb`` (resuming an interrupted
   download), check its SHA-256 against the digest GitHub publishes, and check the app can
   read publications from it, before it replaces the current file (kept as ``.previous``);
3. load its research mart into PostgreSQL, unless that release is already loaded.

Each step is skipped when it is already done, so running it again is safe; a lock file
stops two runs from overlapping.
"""

from __future__ import annotations

import fcntl
import hashlib
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import httpx

from ihub.mart.research import is_available
from ihub.warehouse.load import LoadResult, load_mart, loaded_release

logger = logging.getLogger(__name__)

REPOSITORY = "DataLab-UNZA/ihub-data-analytics-platform"
API_URL = "https://api.github.com"
ASSET = "ihub.duckdb"
TAG_PREFIX = "data-"
CHUNK_BYTES = 1 << 20


class RefreshError(Exception):
    """The new data was not installed; the current data is unchanged."""


@dataclass(frozen=True)
class DataRelease:
    """One published data release: its tag, download address and SHA-256 (if published)."""

    tag: str
    url: str
    sha256: str | None


@dataclass(frozen=True)
class RefreshResult:
    """What a refresh did."""

    release: str | None
    downloaded: bool
    loaded: LoadResult | None


def newest_release(client: httpx.Client, repository: str = REPOSITORY) -> DataRelease | None:
    """The newest ``data-*`` release that has an ``ihub.duckdb`` asset, or None."""
    response = client.get(f"{API_URL}/repos/{repository}/releases", params={"per_page": 100})
    response.raise_for_status()
    candidates = sorted(
        (
            release
            for release in response.json()
            if str(release.get("tag_name", "")).startswith(TAG_PREFIX)
            and any(asset.get("name") == ASSET for asset in release.get("assets", []))
        ),
        key=lambda release: release.get("created_at") or "",
    )
    if not candidates:
        return None
    release = candidates[-1]
    asset = next(asset for asset in release["assets"] if asset["name"] == ASSET)
    digest = asset.get("digest") or ""
    return DataRelease(
        tag=release["tag_name"],
        url=asset["browser_download_url"],
        sha256=digest.removeprefix("sha256:").lower() if digest.startswith("sha256:") else None,
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(CHUNK_BYTES):
            digest.update(chunk)
    return digest.hexdigest()


def download(client: httpx.Client, release: DataRelease, partial: Path) -> None:
    """Download the release to ``partial``, continuing a partial file if there is one."""
    have = partial.stat().st_size if partial.exists() else 0
    headers = {"Range": f"bytes={have}-"} if have else {}
    with client.stream("GET", release.url, headers=headers, follow_redirects=True) as response:
        if response.status_code == 416:  # already complete
            return
        response.raise_for_status()
        resumed = response.status_code == 206
        with partial.open("ab" if resumed else "wb") as handle:
            for chunk in response.iter_bytes(CHUNK_BYTES):
                handle.write(chunk)


def _check(release: DataRelease, partial: Path) -> None:
    if release.sha256 is not None:
        if _sha256(partial) != release.sha256:
            partial.unlink(missing_ok=True)
            raise RefreshError(f"{release.tag}: the download does not match its SHA-256")
        logger.info("%s: SHA-256 matches the release", release.tag)
    else:
        logger.warning(
            "%s: the release publishes no SHA-256; relying on the read check", release.tag
        )
    if not is_available(partial):
        partial.unlink(missing_ok=True)
        raise RefreshError(f"{release.tag}: the app cannot read publications from it")


def _install(target: Path, partial: Path) -> None:
    """Swap the checked file in; the old one stays as ``<name>.previous``."""
    if target.exists():
        previous = target.with_name(target.name + ".previous")
        previous.unlink(missing_ok=True)
        os.link(target, previous)
    os.replace(partial, target)


@contextmanager
def _lock(folder: Path) -> Iterator[None]:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".refresh.lock").open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RefreshError("another data refresh is still running") from exc
        yield


def installed_release(target: Path) -> str | None:
    """The release the data file came from, as recorded beside it."""
    stamp = target.with_name(target.name + ".release")
    if not stamp.exists():
        return None
    return stamp.read_text().strip() or None


def refresh(
    target: Path,
    database_url: str | None,
    client: httpx.Client,
    repository: str = REPOSITORY,
) -> RefreshResult:
    """Bring ``target`` and the PostgreSQL mart up to the newest data release."""
    with _lock(target.parent):
        release = newest_release(client, repository)
        if release is None:
            logger.warning("no data release found: keeping the current data")
            return RefreshResult(installed_release(target), downloaded=False, loaded=None)

        downloaded = False
        if installed_release(target) == release.tag and target.exists():
            logger.info("the data file is already %s", release.tag)
        else:
            partial = target.with_name(f"{target.name}.{release.tag}.part")
            for stale in target.parent.glob(f"{target.name}.*.part"):
                if stale != partial:
                    stale.unlink()
            logger.info("downloading %s", release.tag)
            download(client, release, partial)
            _check(release, partial)
            _install(target, partial)
            target.with_name(target.name + ".release").write_text(release.tag + "\n")
            downloaded = True
            logger.info("the data file is now %s", release.tag)

        loaded = None
        if database_url is None:
            logger.info("IHUB_DATABASE_URL is not set: the mart is not loaded into PostgreSQL")
        elif loaded_release(database_url) == release.tag:
            logger.info("PostgreSQL already has %s", release.tag)
        else:
            loaded = load_mart(target, database_url, release.tag)
            logger.info(
                "loaded %s into PostgreSQL: %d rows in %d tables",
                release.tag,
                loaded.total_rows,
                len(loaded.rows),
            )
        return RefreshResult(release.tag, downloaded, loaded)
