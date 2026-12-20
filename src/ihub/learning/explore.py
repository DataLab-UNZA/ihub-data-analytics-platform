"""Moodle activity in the Explore chart builder (ADR-036, ADR-037).

The cleaned, pseudonymised learner events of :mod:`ihub.learning.source` become one in-memory
table, ``moodle_events``. Its learner column is the keyed hash and is never a column a request
can name: it is only counted, so a chart can say how many learners did something, never who.
The dataset is sensitive, so groups of fewer than five learners have their measures hidden.
"""

from __future__ import annotations

from collections.abc import Hashable, Sequence
from typing import Final

from ihub.learning.source import LearningLogsProvider
from ihub.mart import explore
from ihub.mart.explore import Column, Dataset, Metric
from ihub.mart.memory_tables import MemoryTables, Table

SOURCE: Final = "learning"
EVENTS = Table(
    "moodle_events",
    (
        ("course", "VARCHAR"),
        ("course_title", "VARCHAR"),
        ("event_time", "TIMESTAMP"),
        ("event", "VARCHAR"),
        ("kind", "VARCHAR"),
        ("resource", "VARCHAR"),
        ("interaction", "BOOLEAN"),
        ("learner", "VARCHAR"),
    ),
    (),
)

# The event names are records.QUIZ_STARTED and QUIZ_SUBMITTED (a test checks they agree).
_STARTED: Final = "SUM(CASE WHEN e.event = 'Quiz attempt started' THEN 1 ELSE 0 END)"
_SUBMITTED: Final = "SUM(CASE WHEN e.event = 'Quiz attempt submitted' THEN 1 ELSE 0 END)"

MOODLE_ACTIVITY = Dataset(
    name="moodle_activity",
    label="Moodle course activity",
    description=(
        "What learners did on Moodle: every view, quiz attempt and post in the course logs, "
        "with staff and Moodle's own actions set aside. Learners are counted, never named."
    ),
    from_sql="moodle_events e",
    columns=(
        Column("course", "Course", "string", "e.course", description="The course code."),
        Column("course_title", "Course title", "string", "e.course_title"),
        Column(
            "month",
            "Month",
            "string",
            "strftime(e.event_time, '%Y-%m')",
            description="Year and month, e.g. 2026-09.",
        ),
        Column(
            "week",
            "Week starting",
            "string",
            "strftime(date_trunc('week', e.event_time), '%Y-%m-%d')",
            description="The Monday that starts the week.",
        ),
        Column(
            "weekday",
            "Day of the week",
            "string",
            "dayname(e.event_time)",
            sort_expr="isodow(e.event_time)",
        ),
        Column("hour", "Hour of the day", "number", "hour(e.event_time)"),
        Column(
            "kind",
            "Kind of material",
            "string",
            "COALESCE(e.kind, 'Course page and other')",
            description="Files, quizzes, links and videos, pages, forums...",
        ),
        Column("event", "What happened", "string", "e.event"),
        Column("material", "Material", "string", "COALESCE(e.resource, 'Course page and other')"),
        Column(
            "interaction",
            "Doing, not just viewing",
            "boolean",
            "e.interaction",
            description="True for quiz attempts, submissions and posts.",
        ),
    ),
    metrics=(
        Metric(
            "learners",
            "Active learners",
            "COUNT(DISTINCT e.learner)",
            description="Learners with at least one event.",
        ),
        Metric("events", "Events", "COUNT(*)", description="Every view, attempt and post."),
        Metric(
            "events_per_learner",
            "Events per learner",
            "COUNT(*) / NULLIF(COUNT(DISTINCT e.learner), 0)",
            "decimal",
        ),
        Metric(
            "interaction_share",
            "Share of events that are doing",
            "AVG(CASE WHEN e.interaction THEN 1.0 ELSE 0.0 END)",
            "percent",
        ),
        Metric("materials", "Materials opened", "COUNT(DISTINCT e.resource)"),
        Metric("active_days", "Active days", "COUNT(DISTINCT CAST(e.event_time AS DATE))"),
        Metric("quiz_started", "Quiz attempts started", _STARTED),
        Metric("quiz_submitted", "Quiz attempts submitted", _SUBMITTED),
        Metric(
            "quiz_completion",
            "Quiz completion rate",
            "SUM(CASE WHEN e.event = 'Quiz attempt submitted' THEN 1 ELSE 0 END) "
            "/ NULLIF(SUM(CASE WHEN e.event = 'Quiz attempt started' THEN 1 ELSE 0 END), 0)",
            "percent",
            description="Attempts submitted as a share of attempts started.",
        ),
    ),
    time_column="",
    module="learning",
    permission="learning:read",
    source=SOURCE,
    sensitive=True,
    people_metric="learners",
)
DATASETS: tuple[Dataset, ...] = (MOODLE_ACTIVITY,)
explore.register(*DATASETS)


class LearningTables(MemoryTables):
    """The ``moodle_events`` table, built from the learning logs and rebuilt when they change."""

    def __init__(self, logs: LearningLogsProvider) -> None:
        super().__init__()
        self._logs = logs

    def version(self) -> Hashable:
        """The version of the records the tables are built from."""
        source = self._logs()
        return source.version() if source else None

    def tables(self) -> Sequence[Table] | None:
        """The table of the current records, or None when there are none."""
        source = self._logs()
        records = source.load() if source else None
        if records is None or not records.events:
            return None
        titles = records.course_titles
        rows = [
            (
                e.course,
                titles.get(e.course, e.course),
                e.when,
                e.event,
                e.kind,
                e.resource,
                e.interaction,
                e.learner,
            )
            for e in records.events
        ]
        return (Table(EVENTS.name, EVENTS.columns, rows),)
