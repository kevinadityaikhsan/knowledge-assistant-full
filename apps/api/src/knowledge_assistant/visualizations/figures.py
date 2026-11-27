"""Native figures drawn from typed query results, with every number bound by the server."""

import json
import math
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.visualizations.insights import (
    HEADLINE_CHARS,
    BarInsights,
    LineInsights,
    bar_insights,
    infer_unit,
    line_insights,
    resolve_label,
    verify_headline,
)

FIGURE_TYPE = "knowledge-figure"
BAR_TOOL_NAME = "showBarFigure"
MAX_CATEGORIES = 100
MAX_SERIES = 5
LINE_TOOL_NAME = "showLineFigure"
MAX_POINTS = 20
TABLE_TOOL_NAME = "showTable"
MAX_TABLE_COLUMNS = 8
MAX_FIGURE_BYTES = 32_000
MAX_CALL_CHARS = 4000
TITLE_CHARS = 200
# A workbook's footnote marker, such as "(2)", closing a heading or one of its levels.
FOOTNOTE = re.compile(r"\s*\(\d{1,2}\)(?=\s*(?:$|[/:,]))")
# A trailing connector left behind when a colon label has no shared value after it.
DANGLING = re.compile(r"\s+(?:due to|for|of|by|from|in|on|with)$", re.I)

BAR_GUIDANCE = """## Bar figure
showBarFigure draws a bar comparison from one query-result source. Use it rather than an
interface when that source holds the categories and values the question compares. Give the source
number, the label column that names the bars and the value columns to compare, as the result names
them. Optionally add a concise takeaway headline backed by the result's numbers, highlight one
focus category, or name a combined or total benchmark row as baseline. The server reads every
number and label from that result. It is not for dashboards or multi-panel overviews combining
several tables, metrics or sources, trends over ordered periods, policy wording, or values the
result does not hold."""

ADJUST_GUIDANCE = """## Selected bar figure
adjustBarFigure changes the selected bar figure's order or the categories it shows, using the
categories and series it already holds. State the change in one sentence before the call. A change
that needs values, periods or documents the figure does not hold is answered in prose."""


class BarCall(BaseModel):
    """The bar figure's arguments, which name evidence rather than carry numbers."""

    model_config = ConfigDict(extra="forbid")
    source: int = Field(ge=1, description="The number of the query-result source to draw.")
    category: str = Field(
        min_length=1, max_length=200, description="The label column that names each bar."
    )
    values: list[str] = Field(
        min_length=1,
        max_length=MAX_SERIES,
        description=(
            "The numeric value columns to compare, one series each, as the result names them. "
            "The server pairs each with its displayed text."
        ),
    )
    order: str = Field(
        default="result",
        max_length=200,
        description="'result' keeps the result's row order, or a value column sorts the bars.",
    )
    include: list[Literal["totals", "hidden"]] = Field(
        default_factory=list,
        max_length=2,
        description=(
            "Rows a figure leaves out unless the question asks for them: 'totals' for total and "
            "subtotal rows, 'hidden' for rows and columns the workbook hides."
        ),
    )
    headline: str | None = Field(
        default=None,
        max_length=HEADLINE_CHARS,
        description=(
            "Optional concise takeaway headline stating the main finding; every number must "
            "match the bound values or their computed differences, ratios or shares."
        ),
    )
    highlight: str | None = Field(
        default=None,
        max_length=200,
        description="Optional category label to emphasize visually over peer bars.",
    )
    baseline: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "Optional combined, average or total row label to draw as a dashed reference line "
            "instead of a peer bar."
        ),
    )


class LineCall(BaseModel):
    """The line figure's arguments: one line per result row, one point per period column."""

    model_config = ConfigDict(extra="forbid")
    source: int = Field(ge=1, description="The number of the query-result source to draw.")
    category: str = Field(
        min_length=1, max_length=200, description="The label column that names each line."
    )
    values: list[str] = Field(
        min_length=2,
        max_length=MAX_POINTS,
        description=(
            "The numeric value columns in period order, earliest first, one point each, as the "
            "result names them. The server pairs each with its displayed text."
        ),
    )
    include: list[Literal["totals", "hidden"]] = Field(
        default_factory=list,
        max_length=2,
        description=(
            "Rows a figure leaves out unless the question asks for them: 'totals' for total and "
            "subtotal rows, 'hidden' for rows and columns the workbook hides."
        ),
    )
    headline: str | None = Field(
        default=None,
        max_length=HEADLINE_CHARS,
        description=(
            "Optional concise takeaway headline stating the trend; every number must match the "
            "bound values or their computed changes."
        ),
    )
    highlight: str | None = Field(
        default=None,
        max_length=200,
        description="Optional line label to emphasize visually over peer lines.",
    )
    baseline: str | None = Field(
        default=None,
        max_length=200,
        description=(
            "Optional combined, average or total row label to draw as a dashed reference line."
        ),
    )


class TableCall(BaseModel):
    """The table's arguments: the result's columns to show, which the server fills row by row."""

    model_config = ConfigDict(extra="forbid")
    source: int = Field(ge=1, description="The number of the query-result source to list.")
    columns: list[str] = Field(
        min_length=1,
        max_length=MAX_TABLE_COLUMNS,
        description=(
            "The label and value columns to show, in order, as the result names them. The server "
            "shows each value with its displayed text and cell."
        ),
    )
    include: list[Literal["totals", "hidden"]] = Field(
        default_factory=list,
        max_length=2,
        description=(
            "Rows a figure leaves out unless the question asks for them: 'totals' for total and "
            "subtotal rows, 'hidden' for rows and columns the workbook hides."
        ),
    )


class AdjustCall(BaseModel):
    """A change to the selected bar figure's presentation, which needs no new evidence."""

    model_config = ConfigDict(extra="forbid")
    order: str = Field(
        default="result",
        max_length=200,
        description="'result' keeps the result's row order, or a series name sorts the bars.",
    )
    categories: list[str] | None = Field(
        default=None,
        min_length=1,
        max_length=MAX_CATEGORIES,
        description="The figure's category labels to show, or null to show all of them.",
    )


BAR_TOOL = {
    "name": BAR_TOOL_NAME,
    "description": (
        "Draw a bar comparison of values from one query-result source. Not for dashboards or "
        "multi-panel overviews, trends over periods, policy wording or numbers outside that result."
    ),
    "parameters": BarCall.model_json_schema(),
}
LINE_TOOL = {
    "name": LINE_TOOL_NAME,
    "description": (
        "Draw how values from one query-result source change over ordered periods, one line per "
        "row. Not for dashboards or multi-panel overviews, unordered comparisons, policy wording "
        "or numbers outside that result."
    ),
    "parameters": LineCall.model_json_schema(),
}
TABLE_TOOL = {
    "name": TABLE_TOOL_NAME,
    "description": (
        "List the rows of one query-result source with each value's displayed text and cell. Not "
        "for dashboards or multi-panel overviews, a single value, policy wording or numbers "
        "outside that result."
    ),
    "parameters": TableCall.model_json_schema(),
}
TABLE_GUIDANCE = """## Table
showTable lists the rows of one query-result source, for answers that list or look up stored
rows. Use it rather than a Markdown table of those rows, and never retype the result's values.
Name the label and value columns to show, in order, as the result names them. It is not for
dashboards or multi-panel overviews combining several tables or metrics. A single value is
answered in prose."""
LINE_GUIDANCE = """## Line figure
showLineFigure draws how values change across ordered periods from one query-result source, one
line per result row. Use it rather than an interface when that source holds the rows to follow and
one value column per period. Name the label column that names the lines and all period columns
earliest first, as the result names them. Optionally add a concise takeaway headline backed by the
result's numbers, highlight one focus line, or name a combined or total benchmark row as baseline.
A missing value is drawn as a gap. It draws at most five lines and is not for dashboards or
multi-panel overviews combining several tables, metrics or sources, unordered comparisons, or
values the result does not hold."""
ADJUST_TOOL = {
    "name": "adjustBarFigure",
    "description": (
        "Reorder the selected bar figure or choose which of its categories it shows. Not for "
        "new values, periods, documents or categories the figure does not hold."
    ),
    "parameters": AdjustCall.model_json_schema(),
}


class FigureRefused(Exception):
    """A figure call the evidence cannot support, with the reason the reader sees."""


class Series(BaseModel):
    name: str
    values: list[float | None]
    shown: list[str | None]
    cells: list[str | None]


class Category(BaseModel):
    label: str
    row: int


class Line(BaseModel):
    """One result row drawn across the periods, with each point's displayed text and cell."""

    name: str
    row: int
    values: list[float | None]
    shown: list[str | None]
    cells: list[str | None]


class LineContent(BaseModel):
    """A line figure as saved and drawn, with the result's values and their cells."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["line"] = "line"
    status: Literal["ready"] = "ready"
    title: str
    # Optional verified takeaway headline shown above the deterministic title.
    headline: str | None = None
    # The heading level every period shares, stated once rather than in each period.
    subtitle: str | None = None
    # The shared display unit for axis cues and delta formatting without altering displayed cells.
    unit: str | None = None
    category: str
    source: dict[str, str | int]
    periods: list[str] = Field(min_length=2, max_length=MAX_POINTS)
    lines: list[Line] = Field(min_length=1, max_length=MAX_SERIES)
    highlight: str | None = None
    baseline: str | None = None
    insights: LineInsights | None = None
    caveats: list[str]


class TableColumn(BaseModel):
    name: str
    kind: Literal["label", "value"]


class TableRow(BaseModel):
    """One result row: each column's text and worksheet cell, and a value's number."""

    row: int
    text: list[str | None]
    values: list[float | None]
    cells: list[str | None]


class TableContent(BaseModel):
    """A table as saved and drawn, with the result's rows, displayed text and cells."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["table"] = "table"
    status: Literal["ready"] = "ready"
    title: str
    # The heading level every value column shares, stated once rather than in each header.
    subtitle: str | None = None
    unit: str | None = None
    source: dict[str, str | int]
    columns: list[TableColumn] = Field(min_length=1, max_length=MAX_TABLE_COLUMNS)
    rows: list[TableRow] = Field(min_length=1, max_length=MAX_CATEGORIES)
    caveats: list[str]


class BarContent(BaseModel):
    """A bar figure as saved and drawn, with the result's values and their cells."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["bar"] = "bar"
    status: Literal["ready"] = "ready"
    title: str
    # Optional verified takeaway headline shown above the deterministic title.
    headline: str | None = None
    # The heading level every series shares, stated once rather than in each name.
    subtitle: str | None = None
    # The shared display unit for axis cues and delta formatting without altering displayed cells.
    unit: str | None = None
    category: str
    source: dict[str, str | int]
    categories: list[Category] = Field(min_length=1, max_length=MAX_CATEGORIES)
    series: list[Series] = Field(min_length=1, max_length=MAX_SERIES)
    # The series that sorts the bars, largest first, or None for the result's order.
    order: int | None
    highlight: str | None = None
    baseline: str | None = None
    insights: BarInsights | None = None
    caveats: list[str]
    # The rows of the categories shown, or None for all of them.
    selected: list[int] | None = None


def pending(kind: str = "bar") -> dict:
    return {"kind": kind, "status": "pending"}


def refused(reason: str, kind: str = "bar") -> dict:
    return {"kind": kind, "status": "refused", "note": reason}


COLUMN_KINDS = {
    "label": "label",
    "value": "value",
    "shown": "displayed text",
    "row": "worksheet row",
    "other": "other",
}


def result_columns(arguments: dict, sources: list[dict], results: dict[str, dict]) -> str:
    """The columns of the query result a figure call names, with their kinds, or nothing."""
    number = arguments.get("source") if isinstance(arguments, dict) else None
    if not isinstance(number, int) or isinstance(number, bool) or not 1 <= number <= len(sources):
        return ""
    result = results.get(sources[number - 1].get("result_key") or "")
    if result is None:
        return ""
    listed = ", ".join(
        f"{c['name']} ({COLUMN_KINDS[c['kind']]}{', hidden' if c.get('hidden') else ''})"
        for c in result["columns"]
    )
    return f" Source {number}'s columns: {listed}."


def cited(content: dict) -> list[int]:
    """The source numbers a ready figure draws from."""
    return (
        content["sources"]
        if content["kind"] in {"matrix", "dashboard"}
        else [content["source"]["n"]]
    )


def _columns(result: dict) -> dict[str, dict]:
    return {column["name"]: column for column in result["columns"]}


def _left_out(row: int, result: dict, include: list[str]) -> str | None:
    """Why a row stays out of the figure: a total or a hidden row the call did not ask for."""
    meta = result.get("row_meta", {}).get(str(row), {})
    kind = meta.get("kind", "data")
    if kind != "data" and "totals" not in include:
        return kind
    if meta.get("hidden") and "hidden" not in include:
        return "hidden"
    return None


def _result(call: BarCall, sources: list[dict], results: dict[str, dict]) -> dict:
    """The typed result behind the call's source, found by the key its source carries."""
    key = sources[call.source - 1].get("result_key") if call.source <= len(sources) else None
    if key is None or key not in results:
        raise FigureRefused(f"Source {call.source} is not a query result.")
    return results[key]


def _stored(column: dict) -> str:
    return column.get("stored") or column["name"]


def _as_values[C: (BarCall, LineCall)](call: C, result: dict) -> C:
    """The call with each named displayed-text column replaced by the value column it shows."""
    by_stored = {_stored(c): c["name"] for c in result["columns"] if c["kind"] == "value"}
    shown = {
        c["name"]: by_stored.get(_stored(c).removesuffix("_shown"))
        for c in result["columns"]
        if c["kind"] == "shown"
    }

    def value(name: str) -> str:
        return shown.get(name) or name

    update: dict = {"values": [value(name) for name in call.values]}
    if isinstance(call, BarCall):
        update["order"] = value(call.order)
    return call.model_copy(update=update)


def _check_columns(call: BarCall | LineCall, result: dict) -> tuple[str, dict[str, str]]:
    """The result's row column, and the displayed-text column of each value the call names."""
    columns = _columns(result)
    category = columns.get(call.category)
    if category is None or category["kind"] != "label":
        raise FigureRefused("The figure needs a label column from the result.")
    if category.get("hidden") and "hidden" not in call.include:
        raise FigureRefused(f"{call.category} is a column the workbook hides.")
    row = next((c["name"] for c in result["columns"] if c["kind"] == "row"), None)
    if row is None:
        raise FigureRefused("The result does not say which rows its values come from.")
    if len(set(call.values)) != len(call.values):
        raise FigureRefused("Each value column appears once.")
    shown = {}
    for name in call.values:
        column = columns.get(name, {})
        if column.get("kind") != "value" or not column.get("letter"):
            raise FigureRefused(f"{name} is not a stored value column of the result.")
        if column.get("hidden") and "hidden" not in call.include:
            raise FigureRefused(f"{name} is a column the workbook hides.")
        text = f"{_stored(column)}_shown"
        found = [
            c["name"] for c in result["columns"] if c["kind"] == "shown" and _stored(c) == text
        ]
        if not found:
            raise FigureRefused(f"{name} has no displayed text in the result.")
        shown[name] = found[0]
    if isinstance(call, BarCall) and call.order not in {"result", *call.values}:
        raise FigureRefused("The bars sort by one of their value columns or keep the result order.")
    return row, shown


def _value(row: list, at: int, text: int, name: str) -> tuple[float | None, str | None]:
    value, shown = row[at], row[text]
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
    ):
        raise FigureRefused(f"{name} holds a value that is not a number.")
    if value is not None and not shown:
        raise FigureRefused(f"{name} has a value without its displayed text.")
    return (None if value is None else float(value)), (shown or None)


def _bind(call: BarCall | LineCall, result: dict) -> tuple[list, list, set[str], list[list]]:
    """The categories and series read row by row, the kinds of rows left out, and the rows kept."""
    row_column, shown = _check_columns(call, result)
    columns = _columns(result)
    index = {column["name"]: position for position, column in enumerate(result["columns"])}
    categories: list[Category] = []
    series = [
        Series(name=columns[name].get("header") or name, values=[], shown=[], cells=[])
        for name in call.values
    ]
    left_out, seen, kept = set(), set(), []
    for row in result["rows"]:
        number, label = row[index[row_column]], row[index[call.category]]
        whole = isinstance(number, int) and not isinstance(number, bool) and number >= 1
        if not whole or number in seen:
            raise FigureRefused("Every row of the figure needs its own worksheet row.")
        seen.add(number)
        if reason := _left_out(number, result, call.include):
            left_out.add(reason)
            continue
        if label in (None, ""):
            raise FigureRefused("Every row of the figure needs a stored label.")
        kept.append(row)
        categories.append(Category(label=str(label), row=number))
        for name, item in zip(call.values, series, strict=True):
            value, text = _value(row, index[name], index[shown[name]], name)
            item.values.append(value)
            item.shown.append(text)
            item.cells.append(None if value is None else f"{columns[name]['letter']}{number}")
    if not categories:
        raise FigureRefused("The result has no rows to draw.")
    if len(categories) > MAX_CATEGORIES:
        raise FigureRefused(f"A figure shows at most {MAX_CATEGORIES} rows.")
    return categories, series, left_out, kept


LEFT_OUT = {"total": "total rows", "subtotal": "subtotal rows", "hidden": "rows the workbook hides"}


def _caveats(result: dict, left_out: set[str], rows: list[int], drawn: set[str]) -> list[str]:
    """The limit and truncation, and the left-out or included totals and hidden rows."""
    caveats = []
    if result.get("truncated"):
        caveats.append(f"Shows {len(rows)} rows of a longer result.")
    if result.get("limit"):
        caveats.append(f"The query keeps {result['limit']} rows.")
    if left_out:
        named = [LEFT_OUT[kind] for kind in LEFT_OUT if kind in left_out]
        listed = ", ".join(named[:-1]) + " and " + named[-1] if len(named) > 1 else named[0]
        caveats.append(f"Leaves out {listed}.")
    meta = [result.get("row_meta", {}).get(str(row), {}) for row in rows]
    if any(item.get("kind", "data") != "data" for item in meta):
        caveats.append("Includes total or subtotal rows.")
    hidden = [c for c in result["columns"] if c["name"] in drawn and c.get("hidden")]
    if hidden or any(item.get("hidden") for item in meta):
        caveats.append("Includes rows or columns the workbook hides.")
    return caveats


def _plain(text: str) -> str:
    return FOOTNOTE.sub("", text).strip()


def _factored(headers: list[str]) -> tuple[str | None, list[str]]:
    """The leading " / " levels every header shares, and each header without them."""
    levels = [[_plain(level) for level in header.split(" / ")] for header in headers]
    shared = 0
    while levels and all(len(item) > shared + 1 for item in levels):
        if len({tuple(item[: shared + 1]) for item in levels}) > 1:
            break
        shared += 1
    prefix = " / ".join(levels[0][:shared]) if shared else None
    return prefix, [" / ".join(item[shared:]) for item in levels]


def _clean_shared(text: str) -> str:
    if text.endswith(":"):
        text = DANGLING.sub("", text[:-1].rstrip()).strip()
    return text.rstrip(":").strip()


def _shared(shown: set[str], result: dict, kept: list[list]) -> list[str]:
    """The labels every kept row shares beyond the shown columns, a colon label joining the next."""
    shared: list[str] = []
    for position, column in enumerate(result["columns"]):
        values = {row[position] for row in kept}
        if column["kind"] == "label" and column["name"] not in shown and len(values) == 1:
            text = _plain(str(next(iter(values)) or ""))
            if shared and shared[-1].endswith(":"):
                shared[-1] = f"{shared[-1][:-1].rstrip()} {text}".strip()
            elif text and text.casefold() not in {
                item.rstrip(":").strip().casefold() for item in shared
            }:
                shared.append(text)
    return [cleaned for text in shared if (cleaned := _clean_shared(text))]


def _category(call: BarCall | LineCall, result: dict) -> str:
    return _plain(_columns(result)[call.category].get("header") or "")


def _title(call: BarCall, result: dict, series: list[Series], kept: list[list]) -> str:
    """The measure from labels every row shares, then the value headers and the category."""
    category = _category(call, result)
    title = ", ".join([*_shared({call.category}, result, kept), *(item.name for item in series)])
    return (f"{title} by {category}" if category else title)[:TITLE_CHARS]


def _bar_meta(
    call: BarCall,
    result: dict,
    categories: list[Category],
    series: list[Series],
    kept: list[list],
    title: str,
    subtitle: str | None,
) -> dict:
    columns = _columns(result)
    shared = _shared({call.category}, result, kept)
    unit = infer_unit([columns[name] for name in call.values], shared)
    labels = [item.label for item in categories]
    highlight, _ = resolve_label(call.highlight, labels)
    baseline, baseline_at = resolve_label(call.baseline, labels)
    computed, numbers = bar_insights(
        labels, [item.model_dump() for item in series], unit, baseline_at
    )
    texts = [
        title,
        subtitle or "",
        *labels,
        *(item.name for item in series),
        *(t for item in series for t in item.shown if t),
    ]
    headline = verify_headline(call.headline, texts, numbers, [len(categories), len(series)])
    return {
        "headline": headline,
        "unit": unit,
        "highlight": highlight,
        "baseline": baseline,
        "insights": computed,
    }


def bar(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """The bar figure's content, or FigureRefused when the evidence cannot support it."""
    try:
        call = BarCall.model_validate(arguments)
    except ValidationError:
        raise FigureRefused("The figure request was incomplete.") from None
    result = _result(call, sources, results)
    call = _as_values(call, result)
    categories, series, left_out, kept = _bind(call, result)
    if len(categories) == 1 and len(series) == 1:
        raise FigureRefused("A bar comparison needs at least two bars.")
    subtitle, names = _factored([item.name for item in series])
    for item, name in zip(series, names, strict=True):
        item.name = name
    title = _title(call, result, series, kept)
    meta = _bar_meta(call, result, categories, series, kept, title, subtitle)
    content = BarContent(
        title=title,
        subtitle=subtitle,
        category=_category(call, result) or "Category",
        source={
            "n": call.source,
            "document": result["filename"],
            "worksheet": result.get("worksheet") or "",
        },
        categories=categories,
        series=series,
        order=None if call.order == "result" else call.values.index(call.order),
        caveats=_caveats(
            result, left_out, [item.row for item in categories], {call.category, *call.values}
        ),
        **meta,
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_FIGURE_BYTES:
        raise FigureRefused("The figure is too large to draw.")
    return content


def _line_meta(
    call: LineCall,
    result: dict,
    periods: list[str],
    lines: list[Line],
    kept: list[list],
    title: str,
    subtitle: str | None,
) -> dict:
    columns = _columns(result)
    shared = _shared({call.category}, result, kept)
    unit = infer_unit([columns[name] for name in call.values], shared)
    labels = [item.name for item in lines]
    highlight, _ = resolve_label(call.highlight, labels)
    baseline, baseline_at = resolve_label(call.baseline, labels)
    computed, numbers = line_insights(
        periods, [item.model_dump() for item in lines], unit, baseline_at
    )
    texts = [
        title,
        subtitle or "",
        *periods,
        *labels,
        *(t for item in lines for t in item.shown if t),
    ]
    headline = verify_headline(call.headline, texts, numbers, [len(lines), len(periods)])
    return {
        "headline": headline,
        "unit": unit,
        "highlight": highlight,
        "baseline": baseline,
        "insights": computed,
    }


def line(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """The line figure's content, one line per kept row, or FigureRefused when it cannot hold."""
    try:
        call = LineCall.model_validate(arguments)
    except ValidationError:
        raise FigureRefused("The figure request was incomplete.") from None
    result = _result(call, sources, results)
    call = _as_values(call, result)
    rows, periods, left_out, kept = _bind(call, result)
    if len(rows) > MAX_SERIES:
        raise FigureRefused(f"A line figure draws at most {MAX_SERIES} lines.")
    lines = [
        Line(
            name=row.label,
            row=row.row,
            values=[period.values[at] for period in periods],
            shown=[period.shown[at] for period in periods],
            cells=[period.cells[at] for period in periods],
        )
        for at, row in enumerate(rows)
    ]
    if not any(sum(value is not None for value in item.values) > 1 for item in lines):
        raise FigureRefused("A line needs values in at least two periods.")
    subtitle, names = _factored([period.name for period in periods])
    span = f"{names[0]} to {names[-1]}"
    category = _category(call, result)
    title = ", ".join([*_shared({call.category}, result, kept), span])
    built_title = (f"{title} by {category}" if category else title)[:TITLE_CHARS]
    meta = _line_meta(call, result, names, lines, kept, built_title, subtitle)
    content = LineContent(
        title=built_title,
        subtitle=subtitle,
        category=category or "Category",
        source={
            "n": call.source,
            "document": result["filename"],
            "worksheet": result.get("worksheet") or "",
        },
        periods=names,
        lines=lines,
        caveats=_caveats(
            result, left_out, [item.row for item in rows], {call.category, *call.values}
        ),
        **meta,
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_FIGURE_BYTES:
        raise FigureRefused("The figure is too large to draw.")
    return content


def _table_columns(call: TableCall, result: dict) -> tuple[str, dict[str, str]]:
    """The result's row column, and the displayed-text column of each value column named."""
    columns = _columns(result)
    if len(set(call.columns)) != len(call.columns):
        raise FigureRefused("Each column appears once.")
    row = next((c["name"] for c in result["columns"] if c["kind"] == "row"), None)
    if row is None:
        raise FigureRefused("The result does not say which rows its values come from.")
    shown = {}
    for name in call.columns:
        column = columns.get(name, {})
        if column.get("hidden") and "hidden" not in call.include:
            raise FigureRefused(f"{name} is a column the workbook hides.")
        if column.get("kind") == "label":
            continue
        if column.get("kind") != "value" or not column.get("letter"):
            raise FigureRefused(f"{name} is not a stored label or value column of the result.")
        text = f"{_stored(column)}_shown"
        found = [
            c["name"] for c in result["columns"] if c["kind"] == "shown" and _stored(c) == text
        ]
        if not found:
            raise FigureRefused(f"{name} has no displayed text in the result.")
        shown[name] = found[0]
    return row, shown


def _table_row(
    call: TableCall,
    record: list,
    number: int,
    index: dict[str, int],
    shown: dict[str, str],
    columns: dict[str, dict],
) -> TableRow:
    """One result row's text in the named columns, with each value's number and cell."""
    text, values, cells = [], [], []
    for name in call.columns:
        if name in shown:
            value, displayed = _value(record, index[name], index[shown[name]], name)
            text.append(displayed)
            values.append(value)
            cells.append(None if value is None else f"{columns[name]['letter']}{number}")
        else:
            label = record[index[name]]
            letter = columns[name].get("letter")
            text.append(None if label in (None, "") else str(label))
            values.append(None)
            cells.append(f"{letter}{number}" if letter and label not in (None, "") else None)
    return TableRow(row=number, text=text, values=values, cells=cells)


def table(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """The table's content, every value with its displayed text and cell, or FigureRefused."""
    try:
        call = TableCall.model_validate(arguments)
    except ValidationError:
        raise FigureRefused("The table request was incomplete.") from None
    result = _result(call, sources, results)
    by_stored = {_stored(c): c["name"] for c in result["columns"] if c["kind"] == "value"}
    named = {
        c["name"]: by_stored.get(_stored(c).removesuffix("_shown"))
        for c in result["columns"]
        if c["kind"] == "shown"
    }
    call = call.model_copy(update={"columns": [named.get(n) or n for n in call.columns]})
    row_column, shown = _table_columns(call, result)
    columns = _columns(result)
    index = {column["name"]: at for at, column in enumerate(result["columns"])}
    rows, left_out, seen, kept = [], set(), set(), []
    for record in result["rows"]:
        number = record[index[row_column]]
        whole = isinstance(number, int) and not isinstance(number, bool) and number >= 1
        if not whole or number in seen:
            raise FigureRefused("Every row of the table needs its own worksheet row.")
        seen.add(number)
        if reason := _left_out(number, result, call.include):
            left_out.add(reason)
            continue
        kept.append(record)
        rows.append(_table_row(call, record, number, index, shown, columns))
    if not rows:
        raise FigureRefused("The result has no rows to list.")
    if len(rows) > MAX_CATEGORIES:
        raise FigureRefused(f"A table lists at most {MAX_CATEGORIES} rows.")
    if len(rows) == 1 and len(shown) <= 1:
        raise FigureRefused("A single value is answered in prose.")
    values = [name for name in call.columns if name in shown]
    subtitle, headers = _factored([columns[name].get("header") or name for name in values])
    named = dict(zip(values, headers, strict=True))
    # The measure every row shares names the table, or else its worksheet does.
    shared = _shared(set(call.columns), result, kept)
    measure = ", ".join(shared)
    subject = measure or result.get("worksheet") or result["filename"]
    title = f"{subject}: {', '.join(headers) or 'rows'}"
    content = TableContent(
        title=title[:TITLE_CHARS],
        subtitle=subtitle,
        unit=infer_unit([columns[name] for name in values], shared),
        source={
            "n": call.source,
            "document": result["filename"],
            "worksheet": result.get("worksheet") or "",
        },
        columns=[
            TableColumn(
                name=named.get(name)
                or _plain(columns[name].get("header") or "")
                or name.replace("_", " ").capitalize(),
                kind="value" if name in shown else "label",
            )
            for name in call.columns
        ],
        rows=rows,
        caveats=_caveats(result, left_out, [item.row for item in rows], set(call.columns)),
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_FIGURE_BYTES:
        raise FigureRefused("The table is too large to draw.")
    return content


def adjust(arguments: dict, saved: dict) -> dict:
    """A saved bar figure with a new order or set of categories, drawing on no new evidence."""
    try:
        call = AdjustCall.model_validate(arguments)
        content = BarContent.model_validate(saved)
    except ValidationError:
        raise FigureRefused("The figure change was incomplete.") from None
    names = [item.name for item in content.series]
    if call.order not in {"result", *names}:
        raise FigureRefused("The bars sort by one of their series or keep the result order.")
    content.order = None if call.order == "result" else names.index(call.order)
    if call.categories is None:
        content.selected = None
        return content.model_dump()
    rows: dict[str, list[int]] = {}
    for item in content.categories:
        rows.setdefault(item.label.casefold(), []).append(item.row)
    missing = [label for label in call.categories if label.casefold() not in rows]
    if missing:
        raise FigureRefused(f"{missing[0]} is not one of the figure's categories.")
    # A label that names several categories, such as Other under each group, selects every one.
    content.selected = sorted({row for label in call.categories for row in rows[label.casefold()]})
    content.headline = None
    return content.model_dump()
