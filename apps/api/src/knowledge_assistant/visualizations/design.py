"""Chart design from the declared task, the column types and the result's shape, as pure rules."""

import math
from dataclasses import dataclass, field

# Marks one chart shows, beyond which it keeps the largest KEPT and says how many of all it shows.
MAX_ITEMS = 12
KEPT = 10
MAX_TABLE_ROWS = 50
# Parts one share draws before the rest join as Other.
MAX_PARTS = 6
BAR_ROW = 28
LINE_HEIGHT = 220
PANEL_HEIGHT = 96
# Lines whose largest own range spans less than this share of their common axis get own panels.
FLAT_SHARE = 0.1
UNITS = {"percent": "%"}
# Line-end labels: at most this many, ends at least this share of the axis apart, names this long.
MAX_END_LABELS = 4
END_GAP = 0.08
SHORT_NAME = 18


@dataclass
class Series:
    name: str
    values: list[float | None]
    shown: list[str | None]
    cells: list[str | None]
    period: str = ""
    kind: str = "data"


@dataclass
class Frame:
    """The checked result as items along an axis and the series drawn over them."""

    task: str
    axis: list[str]
    ordered: bool
    series: list[Series]
    kind: str
    unit: str = ""
    focus: list[str] = field(default_factory=list)
    form: str | None = None
    # Series that are table rows and periods that are columns, as in a trend over period columns.
    wide: bool = False
    references: list[Series] = field(default_factory=list)
    whole: Series | None = None
    total: int = 0
    lowest_first: bool = False


def unit_text(kind: str, unit: str) -> str:
    return UNITS.get(kind, unit if kind in ("amount", "measure") else "")


def _nice(span: float) -> float:
    if span <= 0:
        return 1.0
    power = 10 ** math.floor(math.log10(span))
    return next(step * power for step in (1, 2, 2.5, 5, 10) if span / (step * power) <= 5)


def fitted(values: list[float]) -> dict:
    """A line axis fitted to the data with a margin and round ends, which never forces zero in."""
    low, high = min(values), max(values)
    margin = (high - low) * 0.05
    low, high = low - margin, high + margin
    step = _nice((high - low) or abs(high) or 1)
    return {
        # Rounding drops the binary remainder that the axis would print.
        "min": round(math.floor(low / step) * step, 10),
        "max": round(math.ceil(high / step) * step, 10),
        "step": step,
    }


def by_value(frame: Frame) -> list[int]:
    """Item positions from the largest value down, or from the lowest up when that is asked for."""
    lead = frame.series[-1].values
    sign = 1 if frame.lowest_first else -1
    return sorted(range(len(lead)), key=lambda at: (lead[at] is None, sign * (lead[at] or 0.0)))


def ranked(frame: Frame) -> list[int]:
    """Item positions in draw order: natural for periods and ordinal items, else by value."""
    if frame.ordered or not frame.series:
        return list(range(len(frame.axis)))
    return by_value(frame)


def _reorder(frame: Frame, order: list[int]) -> None:
    frame.axis = [frame.axis[at] for at in order]
    # References along a bar chart hold one value per series, so only the series follow the items.
    for item in frame.series:
        for name in ("values", "shown", "cells"):
            setattr(item, name, [getattr(item, name)[at] for at in order])


def _other_last(frame: Frame) -> None:
    order = sorted(range(len(frame.axis)), key=lambda at: frame.axis[at].casefold() == "other")
    _reorder(frame, order)


def _roles(frame: Frame, names: list[str], colors: dict[str, int]) -> list[str]:
    """Each mark's role: the focus takes the accent and the rest the neutral, else its own color."""
    wanted = {name.casefold() for name in frame.focus}
    if wanted & {name.casefold() for name in names}:
        return ["accent" if name.casefold() in wanted else "muted" for name in names]
    if len(names) == 1 or frame.form != "line" and len(frame.series) == 1:
        return ["accent"] * len(names)
    return [f"series-{colors.get(name, at) % 5 + 1}" for at, name in enumerate(names)]


def _form(frame: Frame) -> str:
    count = len(frame.series)
    if frame.form == "table" or frame.task == "table":
        return "table"
    if frame.form == "line" or frame.task == "trend" and frame.form != "bar":
        if len(frame.axis) >= 3:
            return "line"
        return "dumbbell" if count >= 2 and len(frame.axis) == 2 else "bar"
    if frame.task == "share" and count > 1:
        return "stacked"
    if count == 2 and all(item.period for item in frame.series):
        return "dumbbell"
    return "grouped" if count > 1 else "bar"


def _flat(frame: Frame) -> bool:
    """Whether lines sit so far apart, against how much each moves, that one axis flattens them."""
    spans = [
        max(v for v in s.values if v is not None) - min(v for v in s.values if v is not None)
        for s in frame.series
    ]
    every = [v for s in frame.series for v in s.values if v is not None]
    common = max(every) - min(every)
    return len(frame.series) > 1 and common > 0 and max(spans) / common < FLAT_SHARE


def _end_labels(frame: Frame, scale: dict) -> str | None:
    """Labels at the line ends, named when names are short, and only where the ends stand apart."""
    if len(frame.series) > MAX_END_LABELS:
        return None
    drawn = [*frame.series, *frame.references]
    ends = sorted(next((v for v in reversed(s.values) if v is not None), 0) for s in drawn)
    span = (scale["max"] - scale["min"]) or 1
    if any((b - a) / span < END_GAP for a, b in zip(ends, ends[1:], strict=False)):
        return None
    return "name" if max(len(s.name) for s in frame.series) <= SHORT_NAME else "value"


def _height(form: str, frame: Frame) -> int:
    if form == "line":
        return PANEL_HEIGHT * len(frame.series) if _flat(frame) else LINE_HEIGHT
    rows = len(frame.series) if form == "stacked" else len(frame.axis)
    per = BAR_ROW + (12 * (len(frame.series) - 1) if form == "grouped" else 0)
    return rows * per + (24 if frame.references or form in ("dumbbell", "stacked") else 8)


def _table(frame: Frame, unit: str) -> dict:
    """Every drawn value as rows to read, which the card's table view and the downloads use."""
    if frame.wide:
        columns = [
            {"name": "", "numeric": False},
            *({"name": p, "numeric": True} for p in frame.axis),
        ]
        rows = [[s.name, *(t or "" for t in s.shown)] for s in [*frame.series, *frame.references]]
        cells = [[None, *s.cells] for s in [*frame.series, *frame.references]]
    else:
        columns = [
            {"name": "", "numeric": False},
            *({"name": s.name, "numeric": True} for s in frame.series),
        ]
        rows = [
            [item, *(s.shown[at] or "" for s in frame.series)] for at, item in enumerate(frame.axis)
        ]
        cells = [[None, *(s.cells[at] for s in frame.series)] for at in range(len(frame.axis))]
        for reference in frame.references:
            rows.append([reference.name, *(t or "" for t in reference.shown)])
            cells.append([None, *reference.cells])
    return {
        "columns": columns,
        "rows": rows[:MAX_TABLE_ROWS],
        "cells": cells[:MAX_TABLE_ROWS],
        "unit": unit,
    }


def design(frame: Frame, caption: dict, title: str, colors: dict[str, int]) -> dict:
    """The render spec: form, ordered marks with their roles, labels, axis, size and caption."""
    form = _form(frame)
    if form in ("bar", "grouped") and frame.task in ("compare", "share", "breakdown"):
        _reorder(frame, ranked(frame))
        if frame.task == "share":
            _other_last(frame)
    unit = unit_text(frame.kind, frame.unit)
    spec: dict = {
        "form": form,
        "axis": frame.axis,
        "series": [
            {
                "name": item.name,
                "values": item.values,
                "shown": item.shown,
                "cells": item.cells,
                "period": item.period,
            }
            for item in frame.series
        ],
        "references": [
            {"name": item.name, "values": item.values, "shown": item.shown}
            for item in frame.references
        ],
        "unit": unit,
        "caption": caption,
        "title": title,
        "table": _table(frame, unit),
    }
    if form == "table":
        spec["height"] = 0
        return spec
    names = (
        [s.name for s in frame.series] if form in ("line", "grouped", "dumbbell") else frame.axis
    )
    roles = _roles(frame, names, colors)
    if form in ("grouped", "dumbbell") and all(item.period for item in frame.series):
        # Periods share one hue, light for the earliest and dark for the latest.
        count = len(frame.series)
        roles = [f"shade-{round(at / max(1, count - 1) * 100)}" for at in range(count)]
        focus = _roles(frame, frame.axis, colors)
        spec["item_roles"] = focus if "accent" in focus and "muted" in focus else None
    spec["roles"] = roles
    if form == "line":
        every = [v for s in [*frame.series, *frame.references] for v in s.values if v is not None]
        spec["multiples"] = _flat(frame)
        if spec["multiples"]:
            spec["panel_ranges"] = [
                fitted([v for v in s.values if v is not None]) for s in frame.series
            ]
        spec["axis_range"] = fitted(every)
        spec["end_labels"] = _end_labels(frame, spec["axis_range"])
        spec["legend"] = len(frame.series) >= 2
    else:
        spec["legend"] = form in ("grouped", "dumbbell", "stacked")
    spec["height"] = _height(form, frame)
    return spec
