"""Draws a report's charts as PNG images with matplotlib (ADR-021).

The data comes from :class:`ihub.reporting.report.Chart`, built once by ``build_report``; the
dashboard draws the same data in the browser. Figures are made with the object-oriented API on
the Agg canvas, never ``pyplot``, so no global state is shared between requests.

Colours follow the entity (a funding source keeps its colour whatever else is shown) and the
palette was checked for colour-blind readers; every chart has a legend or direct labels, and
the same numbers are in the table beside it.
"""

from __future__ import annotations

import io
import math

from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure

from ihub.reporting.report import Chart, Report

#: Validated categorical order; the first two are the dashboard's pair.
PALETTE = ("#2893B3", "#C2571A", "#6A4CE2", "#008A17", "#E24D8B")
INK, MUTED, GRID, SURFACE = "#222222", "#666666", "#DDDDDD", "#FFFFFF"
#: "Other" is drawn neutral, so the named kinds keep the five checked colours (the dashboard too).
OTHER, OTHER_LABEL = "#8C8C8C", "Other"
SIZE = (8.0, 4.5)  # inches
DPI = 150


def _nice_ceiling(value: int) -> int:
    """1, 2, 5, 10, 20, 50 … at or above ``value`` (at least 1)."""
    if value <= 1:
        return 1
    step = 10 ** math.floor(math.log10(value))
    return next(n * step for n in (1, 2, 5, 10) if n * step >= value)


def _figure(polar: bool = False):
    figure = Figure(figsize=SIZE, dpi=DPI, facecolor=SURFACE)
    FigureCanvasAgg(figure)
    axes = figure.add_subplot(projection="polar" if polar else None)
    axes.set_facecolor(SURFACE)
    return figure, axes


def _plain(axes, keep: tuple[str, ...] = ("bottom",)) -> None:
    for side, spine in axes.spines.items():
        spine.set_visible(side in keep)
        spine.set_color(GRID)
    axes.tick_params(colors=MUTED, labelcolor=INK, length=0)


def _legend(axes, count: int, **where) -> None:
    if count > 1:
        axes.legend(frameon=False, labelcolor=INK, ncols=count, **where)


def _radar(chart: Chart):
    figure, axes = _figure(polar=True)
    spokes = len(chart.categories)
    angles = [2 * math.pi * i / spokes for i in range(spokes)]
    top = _nice_ceiling(max((v for s in chart.series for v in s.values), default=0))
    for index, series in enumerate(chart.series):
        colour = PALETTE[index]
        values = list(series.values)
        axes.plot([*angles, angles[0]], [*values, values[0]], color=colour, linewidth=2)
        axes.fill([*angles, angles[0]], [*values, values[0]], color=colour, alpha=0.15)
        axes.scatter(angles, values, color=colour, s=24, zorder=3, label=series.name)
    axes.set_theta_offset(math.pi / 2)  # the first spoke at the top, then clockwise
    axes.set_theta_direction(-1)
    axes.set_ylim(0, top)  # one scale on every spoke
    axes.set_yticks([top / 2, top])
    axes.set_yticklabels([f"{top / 2:g}", f"{top:g}"], color=MUTED, fontsize=8)
    axes.set_xticks(angles)
    axes.set_xticklabels(chart.categories, color=INK, fontsize=9)
    axes.tick_params(axis="x", pad=10)
    axes.grid(color=GRID)
    axes.spines["polar"].set_color(GRID)
    _legend(axes, len(chart.series), loc="upper left", bbox_to_anchor=(1.05, 1.1))
    return figure


def _diverging(chart: Chart):
    """Two series either side of a centre line: the first to the left, the second right."""
    figure, axes = _figure()
    left, right = chart.series
    rows = range(len(chart.categories))
    widest = _nice_ceiling(max([*left.values, *right.values], default=0))
    axes.barh(rows, [-v for v in left.values], color=PALETTE[0], height=0.55, label=left.name)
    axes.barh(rows, right.values, color=PALETTE[1], height=0.55, label=right.name)
    for row, (a, b) in enumerate(zip(left.values, right.values, strict=True)):
        axes.text(-a - widest * 0.02, row, str(a), va="center", ha="right", color=INK, fontsize=9)
        axes.text(b + widest * 0.02, row, str(b), va="center", ha="left", color=INK, fontsize=9)
    axes.set_xlim(-widest * 1.2, widest * 1.2)
    axes.axvline(0, color=MUTED, linewidth=1)
    axes.set_yticks(list(rows), chart.categories, fontsize=9)
    axes.invert_yaxis()
    ticks = axes.get_xticks()
    axes.set_xticks(ticks, [f"{abs(t):g}" for t in ticks])
    axes.set_xlim(-widest * 1.2, widest * 1.2)
    _plain(axes)
    _legend(axes, 2, loc="lower center", bbox_to_anchor=(0.5, 1.0))
    figure.tight_layout()
    return figure


def _donut(chart: Chart):
    figure, axes = _figure()
    (series,) = chart.series
    pairs = enumerate(zip(chart.categories, series.values, strict=True))
    shown = [(i, label, v) for i, (label, v) in pairs if v]  # no wedge or label for an empty slice
    wedges, _ = axes.pie(
        [v for _, _, v in shown],
        colors=[
            OTHER if label == OTHER_LABEL else PALETTE[i % len(PALETTE)] for i, label, _ in shown
        ],
        startangle=90,
        counterclock=False,
        wedgeprops={"width": 0.38, "edgecolor": SURFACE, "linewidth": 2},
    )
    axes.text(0, 0, f"{sum(series.values)}\n{series.name.lower()}", ha="center", va="center")
    axes.legend(
        wedges,
        [f"{label} ({value})" for _, label, value in shown],
        frameon=False,
        labelcolor=INK,
        loc="center left",
        bbox_to_anchor=(1.0, 0.5),
    )
    axes.set_aspect("equal")
    figure.tight_layout()
    return figure


def _stacked_columns(chart: Chart):
    figure, axes = _figure()
    columns = range(len(chart.categories))
    base = [0] * len(chart.categories)
    for index, series in enumerate(chart.series):
        axes.bar(
            columns,
            series.values,
            bottom=base,
            width=0.55,
            color=PALETTE[index],
            edgecolor=SURFACE,
            linewidth=2,
            label=series.name,
        )
        base = [b + v for b, v in zip(base, series.values, strict=True)]
    for column, total in zip(columns, base, strict=True):
        axes.annotate(
            str(total),
            (column, total),
            xytext=(0, 3),
            textcoords="offset points",
            ha="center",
            va="bottom",
            color=INK,
            fontsize=9,
        )
    axes.set_xticks(list(columns), chart.categories, fontsize=9)
    axes.set_ylim(0, _nice_ceiling(max(base, default=0)) * 1.15)
    axes.yaxis.get_major_locator().set_params(integer=True)
    axes.grid(axis="y", color=GRID)
    axes.set_axisbelow(True)
    _plain(axes)
    _legend(axes, len(chart.series), loc="lower center", bbox_to_anchor=(0.5, 1.0))
    figure.tight_layout()
    return figure


_DRAW = {
    "radar": _radar,
    "diverging": _diverging,
    "donut": _donut,
    "stacked_columns": _stacked_columns,
}


def render(chart: Chart) -> bytes:
    """One chart as PNG bytes."""
    figure = _DRAW[chart.kind](chart)
    buffer = io.BytesIO()
    figure.savefig(buffer, format="png", dpi=DPI, facecolor=SURFACE, bbox_inches="tight")
    return buffer.getvalue()


def render_all(report: Report) -> dict[str, bytes]:
    """Every chart of a report, by key, drawn once for whichever file is being written."""
    return {chart.key: render(chart) for chart in report.charts}
