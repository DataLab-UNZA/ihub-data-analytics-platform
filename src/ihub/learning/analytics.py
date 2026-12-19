"""Learning dashboard aggregates (ADR-036): the mart step.

Only aggregates leave this module. A count of 1 to 4 people in a breakdown is suppressed (None,
shown as "fewer than 5") and a share needs at least 10 people behind it. No row is returned,
no hash and no name: the dashboard shows how a course is used, never who used it. Charts come
back in the shape of an explore query result (``columns`` and ``rows``), so the web app draws
them with the same chart component as Explore and the student dashboard.
"""

from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from ihub.learning.records import (
    KIND_ORDER,
    MODULE_VIEWED,
    QUIZ_STARTED,
    QUIZ_SUBMITTED,
    Event,
)
from ihub.learning.source import LearningRecords

MIN_COUNT = 5
"""Counts below this (and above zero) are suppressed."""
MIN_BASE = 10
"""A share is only given when it rests on at least this many people or events."""
TOP_MATERIALS = 10
WEEKDAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
HOURS_PER_BAND = 3
BANDS = tuple(f"{h:02d}-{h + HOURS_PER_BAND:02d}" for h in range(0, 24, HOURS_PER_BAND))
DEPTH_BANDS: tuple[tuple[str, int, int], ...] = (
    ("1 week", 1, 1),
    ("2-3 weeks", 2, 3),
    ("4-7 weeks", 4, 7),
    ("8-11 weeks", 8, 11),
    ("12 weeks or more", 12, 10_000),
)
PEAK_FACTOR = 2
BUSY_MONTH_SHARE = 40
"""A month is worth remarking on when it holds at least this percentage of all events."""
MIN_MONTHS = 2


@dataclass(frozen=True)
class Selection:
    """The dashboard's filter: one course, or all."""

    course: str | None = None

    def matches(self, event: Event) -> bool:
        """True when ``event`` belongs to the selected course (or no course is selected)."""
        return not self.course or event.course == self.course


def shown(count: int) -> int | None:
    """A count as it may be shown: None when it is small enough to point at someone."""
    return None if 0 < count < MIN_COUNT else count


def share(part: int, whole: int) -> float | None:
    """``part / whole``, or None when it is not meaningful or not safe to show."""
    if whole < MIN_BASE or shown(part) is None:
        return None
    return round(part / whole, 4)


def _result(
    dims: Sequence[tuple[str, str]], metrics: Sequence[tuple[str, str]], rows: list[list[Any]]
) -> dict[str, Any]:
    """An explore-shaped result. ``dims`` and ``metrics`` are (label, format) pairs."""
    columns = [
        {"key": f"c{i}", "label": label, "type": "string", "is_metric": False, "format": fmt}
        for i, (label, fmt) in enumerate(dims)
    ] + [
        {"key": f"m{i}", "label": label, "type": "number", "is_metric": True, "format": fmt}
        for i, (label, fmt) in enumerate(metrics)
    ]
    suppressed = sum(1 for row in rows for value in row[len(dims) :] if value is None)
    return {"columns": columns, "rows": rows, "row_count": len(rows), "suppressed": suppressed}


def week_start(day: date) -> date:
    """The Monday of the week containing ``day``."""
    return day - timedelta(days=day.weekday())


def _week_label(day: date) -> str:
    return f"{day.day} {day:%b}"


def _learners(events: Iterable[Event]) -> set[str]:
    return {e.learner for e in events if e.learner}


def _weeks_active(events: Iterable[Event]) -> dict[str, set[date]]:
    weeks: dict[str, set[date]] = defaultdict(set)
    for event in events:
        if event.learner:
            weeks[event.learner].add(week_start(event.when.date()))
    return weeks


def _weekly_active(events: Sequence[Event]) -> dict[str, Any]:
    """Active learners in each week, from the first to the last week with any activity."""
    by_week: dict[date, set[str]] = defaultdict(set)
    for event in events:
        if event.learner:
            by_week[week_start(event.when.date())].add(event.learner)
    if not by_week:
        return _result([("Week starting", "number")], [("Active learners", "number")], [])
    first, last = min(by_week), max(by_week)
    rows: list[list[Any]] = []
    day = first
    while day <= last:
        rows.append([_week_label(day), shown(len(by_week.get(day, ())))])
        day += timedelta(days=7)
    return _result([("Week starting", "number")], [("Active learners", "number")], rows)


def _kind_views(events: Sequence[Event]) -> dict[str, Any]:
    """How often each kind of material was opened."""
    counts = Counter(e.kind for e in events if e.event == MODULE_VIEWED and e.kind)
    rows = [[kind, counts[kind]] for kind in KIND_ORDER if counts[kind]]
    return _result([("Material", "number")], [("Times opened", "number")], rows)


def _time_heatmap(events: Sequence[Event]) -> dict[str, Any]:
    """Events by weekday and three-hour band; cells under 5 are left blank."""
    counts = Counter((e.when.weekday(), e.when.hour // HOURS_PER_BAND) for e in events)
    rows = [
        [WEEKDAYS[day], BANDS[band], count]
        for (day, band), count in sorted(counts.items())
        if count >= MIN_COUNT
    ]
    return _result([("Day", "number"), ("Time of day", "number")], [("Activity", "number")], rows)


def _course_label(code: str, titles: dict[str, str]) -> str:
    """The course's own title, which usually starts with its code, else the code alone."""
    title = titles.get(code, "")
    return title if title.upper().startswith(code.upper()) else f"{code} {title}".strip()


def _by_course(events: Sequence[Event], titles: dict[str, str]) -> dict[str, Any]:
    people: dict[str, set[str]] = defaultdict(set)
    for event in events:
        if event.learner:
            people[event.course].add(event.learner)
    rows = [
        [_course_label(code, titles), shown(len(found))]
        for code, found in sorted(people.items(), key=lambda item: -len(item[1]))
    ]
    return _result([("Course", "number")], [("Active learners", "number")], rows)


def _depth(events: Sequence[Event]) -> dict[str, Any]:
    """How many different weeks each learner was active in, grouped."""
    per_learner = [len(weeks) for weeks in _weeks_active(events).values()]
    rows = [
        [label, shown(sum(low <= n <= high for n in per_learner))]
        for label, low, high in DEPTH_BANDS
        if any(low <= n <= high for n in per_learner)
    ]
    return _result([("Weeks active", "number")], [("Learners", "number")], rows)


def _quizzes(events: Sequence[Event]) -> dict[str, Any]:
    """Quiz attempts started and submitted, week by week."""
    started: Counter[date] = Counter()
    submitted: Counter[date] = Counter()
    for event in events:
        if event.event == QUIZ_STARTED:
            started[week_start(event.when.date())] += 1
        elif event.event == QUIZ_SUBMITTED:
            submitted[week_start(event.when.date())] += 1
    weeks = sorted(set(started) | set(submitted))
    rows = [[_week_label(week), shown(started[week]), shown(submitted[week])] for week in weeks]
    return _result(
        [("Week starting", "number")],
        [("Attempts started", "number"), ("Attempts submitted", "number")],
        rows,
    )


def _top_materials(events: Sequence[Event]) -> dict[str, Any]:
    counts = Counter(
        e.resource for e in events if e.event == MODULE_VIEWED and e.resource and e.kind
    )
    rows = [[title[:70], n] for title, n in counts.most_common(TOP_MATERIALS) if n >= MIN_COUNT]
    return _result([("Material", "number")], [("Times opened", "number")], rows)


def _charts(events: Sequence[Event], titles: dict[str, str]) -> list[dict[str, Any]]:
    def chart(
        id_: str, title: str, question: str, viz: str, result: dict[str, Any], **options: object
    ) -> dict[str, Any]:
        return {
            "id": id_,
            "title": title,
            "question": question,
            "viz": viz,
            "options": options,
            "result": result,
        }

    charts = [
        chart(
            "weekly-active",
            "Active learners each week",
            "How many learners used Moodle, week by week?",
            "area",
            _weekly_active(events),
            show_legend=False,
        ),
        chart(
            "material-mix",
            "What learners open",
            "Which kinds of material do learners open most?",
            "pie",
            _kind_views(events),
            donut=True,
            show_values=True,
        ),
        chart(
            "when-online",
            "When learners are online",
            "On which days and at what times is Moodle busiest?",
            "heatmap",
            _time_heatmap(events),
        ),
        chart(
            "stay-active",
            "How long learners stay active",
            "In how many different weeks was each learner active?",
            "bar",
            _depth(events),
            show_legend=False,
        ),
        chart(
            "by-course",
            "Active learners by course",
            "Which courses reach the most learners?",
            "bar",
            _by_course(events, titles),
            horizontal=True,
            show_legend=False,
        ),
    ]
    if any(e.event in {QUIZ_STARTED, QUIZ_SUBMITTED} for e in events):
        charts.append(
            chart(
                "quiz-attempts",
                "Quiz attempts",
                "When do learners start and submit quizzes?",
                "bar",
                _quizzes(events),
            )
        )
    charts.append(
        chart(
            "top-materials",
            "Most opened materials",
            "Which individual materials are opened most?",
            "bar",
            _top_materials(events),
            horizontal=True,
            show_legend=False,
        )
    )
    return charts


def _median_weeks(events: Sequence[Event]) -> int | None:
    counts = [len(weeks) for weeks in _weeks_active(events).values()]
    return round(statistics.median(counts)) if counts else None


def _kpis(events: Sequence[Event]) -> list[dict[str, Any]]:
    interactions = sum(e.interaction for e in events)
    submitted = sum(e.event == QUIZ_SUBMITTED for e in events)
    return [
        {
            "key": "learners",
            "label": "Active learners",
            "value": shown(len(_learners(events))),
            "format": "number",
            "note": "People who did anything in the logs",
        },
        {
            "key": "events",
            "label": "Learner events",
            "value": len(events),
            "format": "number",
            "note": "Clicks and views, not time spent",
        },
        {
            "key": "courses",
            "label": "Courses",
            "value": len({e.course for e in events}),
            "format": "number",
            "note": "With log downloads loaded",
        },
        {
            "key": "weeks",
            "label": "Median weeks active",
            "value": _median_weeks(events),
            "format": "number",
            "note": "Per learner, across the period",
        },
        {
            "key": "quizzes",
            "label": "Quiz attempts submitted",
            "value": shown(submitted),
            "format": "number",
            "note": "Moodle quizzes only",
        },
        {
            "key": "doing",
            "label": "Doing, not just viewing",
            "value": share(interactions, len(events)),
            "format": "percent",
            "note": "Quiz attempts, submissions and posts",
        },
    ]


def _month_insight(events: Sequence[Event]) -> dict[str, str] | None:
    months = Counter(e.when.strftime("%B %Y") for e in events)
    month, count = months.most_common(1)[0]
    pct = round(100 * count / len(events))
    if len(months) < MIN_MONTHS or pct < BUSY_MONTH_SHARE:
        return None
    return {
        "topic": "Timing",
        "title": f"{pct}% of activity was in {month}",
        "text": "Use drops sharply outside the busiest month. Courses stay open, but learners are"
        " not returning to them.",
    }


def _viewing_insight(events: Sequence[Event]) -> dict[str, str]:
    doing = sum(e.interaction for e in events)
    pct = round(100 * (len(events) - doing) / len(events))
    count = "fewer than 5" if 0 < doing < MIN_COUNT else f"{doing:,}"
    return {
        "topic": "Engagement",
        "title": f"{pct}% of events are viewing",
        "text": f"Only {count} events were learners doing something: a quiz attempt, a submission"
        " or a forum post. The logs show materials being opened far more than being used.",
    }


def _material_insight(events: Sequence[Event]) -> dict[str, str] | None:
    opened = Counter(e.kind for e in events if e.event == MODULE_VIEWED and e.kind)
    if not opened:
        return None
    kind, count = opened.most_common(1)[0]
    pct = round(100 * count / sum(opened.values()))
    return {
        "topic": "Materials",
        "title": f"{kind} are opened most ({pct}%)",
        "text": f"Of everything learners opened, {pct}% was {kind.lower()}.",
    }


def _peak_insight(events: Sequence[Event]) -> dict[str, str] | None:
    cells = Counter((e.when.weekday(), e.when.hour // HOURS_PER_BAND) for e in events)
    (day, band), peak = cells.most_common(1)[0]
    average = len(events) / (len(WEEKDAYS) * len(BANDS))
    if peak < MIN_BASE * MIN_COUNT or peak < PEAK_FACTOR * average:
        return None
    return {
        "topic": "Timing",
        "title": f"{WEEKDAYS[day]} {BANDS[band]}h is the busiest time",
        "text": f"{round(peak / average, 1)} times the average for a time slot. A timed lab or quiz"
        " usually causes a spike like this.",
    }


def _stay_insight(events: Sequence[Event]) -> dict[str, str] | None:
    weeks = _median_weeks(events)
    if weeks is None:
        return None
    unit = "week" if weeks == 1 else "weeks"
    return {
        "topic": "Retention",
        "title": f"Half of learners were active in {weeks} {unit} or fewer",
        "text": "Counted across the whole period loaded, not per semester.",
    }


def _insights(events: Sequence[Event]) -> list[dict[str, str]]:
    """Plain statements worked out from the selection; none when too few learners to be safe."""
    if len(_learners(events)) < MIN_BASE or len(events) < MIN_BASE:
        return []
    found = (
        _month_insight(events),
        _viewing_insight(events),
        _material_insight(events),
        _peak_insight(events),
        _stay_insight(events),
    )
    return [item for item in found if item]


def _coverage(records: LearningRecords, events: Sequence[Event]) -> list[str]:
    if not events:
        return ["No activity in this selection."]
    first, last = min(e.when for e in events), max(e.when for e in events)
    notes = [
        f"Moodle course logs for {len({e.course for e in events})} course(s), from"
        f" {first:%d %B %Y} to {last:%d %B %Y}.",
        "The logs record views and clicks. They hold no grades, no time spent and no enrolment"
        " list, so this shows how courses are used, not how well learners do, and it cannot show"
        " who is enrolled but never signed in.",
    ]
    if records.staff_accounts:
        notes.append(
            f"{records.staff_accounts} accounts that run courses (recognised by what they do, as"
            " the logs have no role column) are left out."
        )
    return notes


def _quality(records: LearningRecords, events: Sequence[Event]) -> list[dict[str, Any]]:
    return [
        {"label": "Log files read", "value": len(records.files)},
        {"label": "Rows read", "value": records.rows_read},
        {"label": "Rows with an unreadable time", "value": records.rows_unusable},
        {"label": "Repeated rows merged (re-downloads)", "value": records.duplicates_merged},
        {"label": "Moodle's own scheduled actions set aside", "value": records.system_events},
        {"label": "Course staff accounts set aside", "value": records.staff_accounts},
        {"label": "Learner events counted", "value": len(events)},
    ]


def dashboard(records: LearningRecords, selection: Selection | None = None) -> dict[str, Any]:
    """Everything the Learning dashboard shows for one selection (all courses by default)."""
    selection = selection or Selection()
    events = [e for e in records.events if selection.matches(e)]
    courses = sorted({e.course for e in records.events})
    return {
        "available": True,
        "selection": {"course": selection.course},
        "options": {
            "courses": [
                {"code": code, "title": records.course_titles.get(code, "")} for code in courses
            ]
        },
        "kpis": _kpis(events),
        "insights": _insights(events),
        "charts": _charts(events, records.course_titles) if events else [],
        "coverage": _coverage(records, events),
        "quality": _quality(records, events),
        "skipped_files": list(records.skipped),
        "min_count": MIN_COUNT,
    }


def headline(records: LearningRecords) -> dict[str, Any]:
    """The few figures the institutional dashboard could show."""
    kpis = {k["key"]: k["value"] for k in _kpis(list(records.events))}
    return {
        "available": True,
        "learners": kpis["learners"],
        "courses": kpis["courses"],
        "events": kpis["events"],
    }
