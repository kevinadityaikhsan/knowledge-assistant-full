"""Native figures drawn from typed query results, with every number bound by the server."""

import json
import math
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

FIGURE_TYPE = "knowledge-figure"
BAR_TOOL_NAME = "showBarFigure"
MAX_CATEGORIES = 100
MAX_SERIES = 5
MAX_FIGURE_BYTES = 32_000
MAX_CALL_CHARS = 4000

BAR_GUIDANCE = """## Bar figure
showBarFigure draws a bar comparison from one query-result source. Give the source number, the
label column that names the bars and the value columns to compare. The server reads every number
and label from that result, so state the takeaway and its caveats in prose before the call and
leave the values to the figure. It is not for trends over ordered periods, policy wording, or
values the result does not hold."""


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
        description="The value columns to compare, one series each, as the result names them.",
    )
    order: str = Field(
        default="result",
        max_length=200,
        description="'result' keeps the result's row order, or a value column sorts the bars.",
    )


BAR_TOOL = {
    "name": BAR_TOOL_NAME,
    "description": (
        "Draw a bar comparison of values from one query-result source. Not for trends over "
        "periods, policy wording or numbers outside that result."
    ),
    "parameters": BarCall.model_json_schema(),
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


class BarContent(BaseModel):
    """A bar figure as saved and drawn, with the result's values and their cells."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["bar"] = "bar"
    status: Literal["ready"] = "ready"
    title: str
    category: str
    source: dict[str, str | int]
    categories: list[Category] = Field(min_length=1, max_length=MAX_CATEGORIES)
    series: list[Series] = Field(min_length=1, max_length=MAX_SERIES)
    # The series that sorts the bars, largest first, or None for the result's order.
    order: int | None
    caveats: list[str]


def pending(kind: str = "bar") -> dict:
    return {"kind": kind, "status": "pending"}


def refused(reason: str, kind: str = "bar") -> dict:
    return {"kind": kind, "status": "refused", "note": reason}


def _columns(result: dict) -> dict[str, dict]:
    return {column["name"]: column for column in result["columns"]}


def _excluded(row: int, result: dict) -> bool:
    meta = result.get("row_meta", {}).get(str(row), {})
    return meta.get("kind", "data") != "data" or bool(meta.get("hidden"))


def _result(call: BarCall, sources: list[dict], results: dict[str, dict]) -> dict:
    """The typed result behind the call's source, found by the key its source carries."""
    key = sources[call.source - 1].get("result_key") if call.source <= len(sources) else None
    if key is None or key not in results:
        raise FigureRefused(f"Source {call.source} is not a query result.")
    return results[key]


def _check_columns(call: BarCall, columns: dict[str, dict]) -> None:
    category = columns.get(call.category)
    if category is None or category["kind"] != "label":
        raise FigureRefused("The bars need a label column from the result.")
    if columns.get("_row", {}).get("kind") != "row":
        raise FigureRefused("The result does not say which rows its values come from.")
    if len(set(call.values)) != len(call.values):
        raise FigureRefused("Each value column appears once.")
    for name in call.values:
        column = columns.get(name, {})
        if column.get("kind") != "value" or not column.get("letter"):
            raise FigureRefused(f"{name} is not a stored value column of the result.")
        if columns.get(f"{name}_shown", {}).get("kind") != "shown":
            raise FigureRefused(f"{name} has no displayed text in the result.")
    if call.order not in {"result", *call.values}:
        raise FigureRefused("The bars sort by one of their value columns or keep the result order.")


def _value(row: list, index: dict[str, int], name: str) -> tuple[float | None, str | None]:
    value, shown = row[index[name]], row[index[f"{name}_shown"]]
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value)
    ):
        raise FigureRefused(f"{name} holds a value that is not a number.")
    if value is not None and not shown:
        raise FigureRefused(f"{name} has a value without its displayed text.")
    return (None if value is None else float(value)), (shown or None)


def _bind(call: BarCall, result: dict, columns: dict[str, dict]) -> tuple[list, list, int]:
    """The categories and series read row by row from the result, and the rows left out."""
    index = {column["name"]: position for position, column in enumerate(result["columns"])}
    categories: list[Category] = []
    series = [
        Series(name=columns[name].get("header") or name, values=[], shown=[], cells=[])
        for name in call.values
    ]
    excluded, seen = 0, set()
    for row in result["rows"]:
        number, label = row[index["_row"]], row[index[call.category]]
        whole = isinstance(number, int) and not isinstance(number, bool) and number >= 1
        if not whole or number in seen or label in (None, ""):
            raise FigureRefused("Every bar needs a stored label and its own worksheet row.")
        seen.add(number)
        if _excluded(number, result):
            excluded += 1
            continue
        categories.append(Category(label=str(label), row=number))
        for name, item in zip(call.values, series, strict=True):
            value, shown = _value(row, index, name)
            item.values.append(value)
            item.shown.append(shown)
            item.cells.append(None if value is None else f"{columns[name]['letter']}{number}")
    if not categories:
        raise FigureRefused("The result has no rows to draw.")
    if len(categories) > MAX_CATEGORIES:
        raise FigureRefused(f"A figure shows at most {MAX_CATEGORIES} bars.")
    return categories, series, excluded


def _caveats(result: dict, excluded: int) -> list[str]:
    caveats = []
    if result.get("truncated"):
        caveats.append("The result has more rows than the figure shows.")
    if result.get("limit"):
        caveats.append(f"The query keeps {result['limit']} rows.")
    if excluded:
        caveats.append("Total, subtotal and hidden rows are left out.")
    return caveats


def bar(arguments: dict, sources: list[dict], results: dict[str, dict]) -> dict:
    """The bar figure's content, or FigureRefused when the evidence cannot support it."""
    try:
        call = BarCall.model_validate(arguments)
    except ValidationError:
        raise FigureRefused("The figure request was incomplete.") from None
    result = _result(call, sources, results)
    columns = _columns(result)
    _check_columns(call, columns)
    categories, series, excluded = _bind(call, result, columns)
    label = columns[call.category].get("header") or call.category
    content = BarContent(
        title=f"{' and '.join(item.name for item in series)} by {label}",
        category=label,
        source={
            "n": call.source,
            "document": result["filename"],
            "worksheet": result.get("worksheet") or "",
        },
        categories=categories,
        series=series,
        order=None if call.order == "result" else call.values.index(call.order),
        caveats=_caveats(result, excluded),
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_FIGURE_BYTES:
        raise FigureRefused("The figure is too large to draw.")
    return content
