"""SQL built only from text written in the code, never from a request (ADR-032).

The type ``LiteralString`` (PEP 675) is the guarantee: basedpyright accepts a value of that
type only when every piece of it is a string literal in the source, or is built from such
pieces. :func:`ihub.mart._duckdb.fetch` and Explore's query builder accept nothing else, so a
name or value a person typed cannot reach the SQL text by mistake: names are looked up in
the code's own catalogue, and values travel as bound parameters (``?``).

:func:`compose` fills a template's ``{name}`` slots with such pieces. It keeps queries
readable without string formatting at the call site (which bandit's S608 rightly distrusts).
"""

from __future__ import annotations

from typing import LiteralString, cast


def compose(template: LiteralString, /, **parts: LiteralString) -> LiteralString:
    """``template`` with each ``{name}`` replaced by the code-written SQL in ``parts``."""
    return template.format(**parts)


def placeholders(count: int) -> LiteralString:
    """``?, ?, ...``: one bound parameter for each of ``count`` values (at least one)."""
    if count < 1:
        raise ValueError("A list of parameters needs at least one value.")
    return ", ".join("?" for _ in range(count))


def number(value: int) -> LiteralString:
    """A whole number written into SQL: safe, because an ``int`` renders only as digits."""
    return cast("LiteralString", str(int(value)))
