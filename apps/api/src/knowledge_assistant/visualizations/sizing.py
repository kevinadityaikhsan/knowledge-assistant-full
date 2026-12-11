"""The sizes and value ranges code gives the charts of a checked surface."""

import math
from collections import defaultdict
from collections.abc import Callable

from knowledge_assistant.visualizations import datasets

# CopilotKit's chart height and the room its axes and legend take, with each bar row's own share.
CHART_HEIGHT = 240
CHART_FRAME = 60
BAR_ROW = 28
BAR_SERIES = 14
# Rows a table shows whole, about a screen of them, beyond which CopilotKit's table scrolls.
TABLE_ROWS = 20
# The steps a shared value range is cut into, about as many as an axis labels.
AXIS_STEPS = 5


def series_keys(node: dict) -> list[str]:
    """The columns a chart draws, whether its series name them or describe them."""
    return [s if isinstance(s, str) else s.get("key") for s in node.get("series") or []]


def unit_of(profile: dict) -> tuple[str, str] | None:
    """A value column's kind and unit, or None when its profile doesn't settle one."""
    kind, unit = profile.get("kind"), profile.get("unit") or ""
    if kind in (None, "mixed") or (kind == "measure" and not unit):
        return None
    return kind, unit


def plotted(query: dict, series: list[str], stacked: bool) -> list[float]:
    """The values a chart's value axis must hold: each series value, or each row's stack."""
    rows = [
        [float(row[name]) for name in series if datasets.is_number(row.get(name))]
        for row in query["rows"]
    ]
    if stacked:
        return [sum(values) for values in rows if values]
    return [value for values in rows for value in values]


def sized(
    operations: list[dict],
    nodes: list[dict],
    queries: dict[str, dict],
    children: Callable[[dict], list[str]],
) -> list[dict]:
    """The operations with room for horizontal bars, long tables scrolled and one range per grid."""
    ranges = _shared_ranges(nodes, queries, children)

    def change(node: dict) -> dict:
        node = _scrolled(_bar_height(node, queries), queries)
        if node.get("id") not in ranges:
            return node
        low, high = ranges[node["id"]]
        return {**node, "yAxis": {**(node.get("yAxis") or {}), "min": low, "max": high}}

    return [_each(operation, change) for operation in operations]


def _each(operation: dict, change: Callable[[dict], dict]) -> dict:
    found = {}
    for key in ("createSurface", "updateComponents"):
        if key in operation:
            nodes = [change(node) for node in operation[key].get("components") or []]
            found[key] = {**operation[key], "components": nodes}
    return {**operation, **found}


def _bar_height(node: dict, queries: dict[str, dict]) -> dict:
    bars = node.get("component") == "Chart" and node.get("chartType", "bar") == "bar"
    if not bars or node.get("layout") != "horizontal" or node.get("height"):
        return node
    rows = len(queries[node["data"]["@path"][1:]]["rows"])
    series = 1 if node.get("stacked") else len(node.get("series") or []) or 1
    band = BAR_ROW + BAR_SERIES * (series - 1)
    return {**node, "height": max(CHART_HEIGHT, CHART_FRAME + band * rows)}


def _scrolled(node: dict, queries: dict[str, dict]) -> dict:
    """A table of many rows, as its template repeats a query's or it writes its own."""
    if node.get("component") != "Table":
        return node
    children = node.get("children")
    path = children.get("path") if isinstance(children, dict) else None
    query = queries.get(str(path).strip("/").removesuffix("_table"))
    rows = query["table"] if query else node.get("rows") or children or []
    return {**node, "stickyHeader": True} if len(rows) > TABLE_ROWS else node


def _shared_ranges(
    nodes: list[dict], queries: dict[str, dict], children: Callable[[dict], list[str]]
) -> dict[str, tuple]:
    """One value range for the charts of one form and unit side by side in a grid."""
    found = {node["id"]: node for node in nodes}
    ranges: dict[str, tuple] = {}
    for grid in (node for node in nodes if node.get("component") == "Grid"):
        groups: dict[tuple, list] = defaultdict(list)
        for chart in _charts_in(grid, found, children):
            query = queries[chart["data"]["@path"][1:]]
            series = series_keys(chart)
            units = {unit_of(query["profile"].get(name) or {}) for name in series}
            form = chart.get("chartType", "bar")
            if len(units) == 1 and None not in units and form not in ("pie", "donut"):
                values = plotted(query, series, bool(chart.get("stacked")))
                groups[(units.pop(), form)].append((chart["id"], values))
        for (_, form), charts in groups.items():
            values = [value for _, found_values in charts for value in found_values]
            if len(charts) < 2 or not values:
                continue
            span = _round_range(0.0 if form in ("bar", "area") else min(values), max(values))
            ranges |= {chart_id: span for chart_id, _ in charts}
    return ranges


def _charts_in(
    grid: dict, found: dict[str, dict], children: Callable[[dict], list[str]]
) -> list[dict]:
    """The charts a grid holds, directly or in its cells, without those of a nested grid."""
    charts, waiting = [], children(grid)
    while waiting:
        item = waiting.pop(0)
        node = found.get(item) if isinstance(item, str) else None
        if node is None or node.get("component") == "Grid":
            continue
        if node.get("component") == "Chart":
            charts.append(node)
        waiting += children(node)
    return charts


def _round_range(low: float, high: float) -> tuple[float, float]:
    """Bounds on round steps, about AXIS_STEPS apart, that hold every value from low to high."""
    span = (high - low) or abs(high) or 1.0
    magnitude = 10 ** math.floor(math.log10(span / AXIS_STEPS))
    step = next(m * magnitude for m in (1, 2, 5, 10) if span / (m * magnitude) <= AXIS_STEPS)
    bottom, top = math.floor(low / step) * step, math.ceil(high / step) * step
    # Equal values still need an axis with room above them.
    return round(bottom, 10), round(top if top > bottom else bottom + step, 10)
