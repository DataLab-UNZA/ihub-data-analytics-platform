"""Keeps the server's research data current (ADR-024).

Each week the pipeline publishes ``ihub.duckdb`` as a GitHub release (``data-YYYY-MM-DD``).
On the VM, :mod:`ihub.warehouse.refresh` downloads the newest one, checks it, puts it where
the API reads it, and loads its research mart into PostgreSQL (:mod:`ihub.warehouse.load`)
so the analytics can be browsed with a database tool such as DBeaver. The API keeps reading
the DuckDB file; PostgreSQL holds a read-only copy of the same tables.
"""
