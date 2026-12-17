"""``python -m ihub.warehouse``: install the newest data release (see :mod:`.refresh`).

Exit status 0 when the data is current, 1 when the new release was refused (the current
data is kept) and 2 when GitHub or PostgreSQL could not be reached.
"""

from __future__ import annotations

import logging
import sys

import httpx
import psycopg

from ihub.settings import get_settings
from ihub.storage import database_url
from ihub.warehouse.refresh import RefreshError, refresh


def main() -> int:
    """Run one refresh with the app's settings."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    settings = get_settings()
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "ihub-warehouse"}
    if settings.ihub_github_token is not None:
        # httpx drops it when GitHub redirects a download to another host.
        headers["Authorization"] = f"Bearer {settings.ihub_github_token.get_secret_value()}"
    try:
        with httpx.Client(headers=headers, timeout=httpx.Timeout(30, read=120)) as client:
            refresh(settings.ihub_duckdb_path, database_url(settings), client)
    except RefreshError as exc:
        logging.exception("%s", exc)
        return 1
    except (httpx.HTTPError, psycopg.Error, OSError) as exc:
        logging.exception("data refresh failed: %s", exc)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
