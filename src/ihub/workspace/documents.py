"""How saved charts and dashboards become JSON documents, the same for every store."""

from __future__ import annotations

import json
from dataclasses import asdict
from datetime import UTC, datetime
from typing import Any

from ihub.workspace.models import Chart, Dashboard


def json_value(value: Any) -> Any:
    """``json.dumps`` fallback: times as ISO 8601 in UTC, sets as sorted lists, tuples as lists."""
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat(timespec="microseconds")
    if isinstance(value, frozenset | set):
        return sorted(value)
    if isinstance(value, tuple):
        return list(value)
    raise TypeError(f"Cannot store {type(value).__name__}")


def to_document(record: Chart | Dashboard) -> str:
    """The record as one JSON document."""
    return json.dumps(asdict(record), default=json_value)
