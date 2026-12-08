"""Query results as the visual agent reads them and a surface's data model holds them."""

import math
import re
from typing import Any

from knowledge_assistant.documents import number_formats
from knowledge_assistant.tables.queries import cell_places


def _plain(value: object, places: int | None) -> object:
    """A value as chart data: numbers at the decimals their column shows, without grouping."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "" if value is None else str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    digits = places if places is not None else number_formats.places(float(value))
    return f"{value:.{digits}f}" if isinstance(value, float) or digits else str(value)


def chart_rows(query: dict) -> list[dict]:
    """A query's chart rows: values as numbers to plot, each beside its source text as `_shown`."""
    values = {column["name"] for column in query["columns"] if column["role"] == "value"}
    return [
        {name: _number(text) if name in values else text for name, text in row.items()}
        | {f"{name}_shown": _grouped(text) for name, text in row.items() if name in values}
        for row in query["rows"]
    ]


def _number(text: object) -> int | float | None:
    if not is_number(text):
        return None
    return float(text) if "." in str(text) else int(str(text))


def _grouped(text: object) -> str:
    """A number's chart text grouped by thousands for a table, and any other text as it is."""
    if not is_number(text):
        return str(text)
    whole, _, decimals = text.partition(".")
    return f"{int(whole):,}" + (f".{decimals}" if decimals else "")


def _profile(
    columns: list[dict], rows: list[dict], units: list[str | None] | None = None
) -> dict[str, dict]:
    """Each value column's range, and a mixed column's units, which choose a form and an axis."""
    profile = {}
    for column in columns:
        values = [float(row[column["name"]]) for row in rows if is_number(row[column["name"]])]
        if column["role"] == "value" and values:
            low, high = min(values), max(values)
            size = max(abs(low), abs(high)) or 1.0
            profile[column["name"]] = {
                "smallest": low,
                "largest": high,
                "spread": round((high - low) / size, 4),
                "kind": column.get("type") or "measure",
                "unit": column.get("unit") or "",
            }
            if column.get("type") == "mixed" and units:
                profile[column["name"]]["units"] = sorted({u for u in units if u})
    return profile


def _dataset(
    key: str,
    columns: list[dict],
    rows: list[dict],
    truncated: bool,
    units: list[str | None] | None = None,
) -> dict:
    """Rows as chart data, the same rows as table text, and the profile of their values."""
    return {
        "key": key,
        "columns": [
            {
                "name": c["name"],
                "label": c.get("label") or c["name"],
                "role": c["role"],
                **({"type": c["type"]} if c.get("type") else {}),
                **({"period": c["period"]} if c.get("period") else {}),
            }
            for c in columns
        ],
        "rows": rows,
        "table": [{name: _grouped(text) for name, text in row.items()} for row in rows],
        "profile": _profile(columns, rows, units),
        "truncated": truncated,
        # Each table row's unit, which a mixed column's turned view gives its own columns.
        "units": units or [],
    }


def prepared(found: dict) -> dict:
    """A query result as the visual agent and the surface's data model read it."""
    columns = [c for c in found["columns"] if c["role"] not in ("row", "meta", "shown")]
    names = [c["name"] for c in found["columns"]]
    rows = [
        {
            c["name"]: _plain(row[names.index(c["name"])], cell_places(c, row, names))
            for c in columns
        }
        for row in found["rows"]
    ]
    at = names.index("_row") if "_row" in names else None
    meta = found.get("row_meta") or {}
    units = (
        [(meta.get(str(row[at])) or {}).get("unit") for row in found["rows"]]
        if at is not None
        else None
    )
    dataset = _dataset(found["key"], columns, rows, bool(found.get("truncated")), units)
    # Only the chart rows are ranked, so a table and a bound cell keep the query's order.
    dataset["rows"] = _ranked(columns, rows)
    return dataset


def _ranked(columns: list[dict], rows: list[dict]) -> list[dict]:
    """Rows named by one unordered label, ranked by their last value, and other rows as they are."""
    labels = [c for c in columns if c["role"] == "label" and len({r[c["name"]] for r in rows}) > 1]
    values = [c["name"] for c in columns if c["role"] == "value"]
    if len(labels) != 1 or labels[0].get("type") not in ("category", "text") or not values:
        return rows
    last = values[-1]
    return sorted(rows, key=lambda row: -float(row[last]) if is_number(row[last]) else math.inf)


def _telling(query: dict) -> list[str]:
    """The label columns that tell the rows apart, as one repeating a value on every row doesn't."""
    labels = [c["name"] for c in query["columns"] if c["role"] == "label"]
    return [n for n in labels if len({row[n] for row in query["rows"]}) > 1]


def across(query: dict) -> dict | None:
    """A query of one value by two labels, as a row per first label and a column per second."""
    values = [c["name"] for c in query["columns"] if c["role"] == "value"]
    telling = _telling(query)
    if len(values) != 1 or len(telling) != 2:
        return None
    row_label, column_label = telling
    names = list(dict.fromkeys(row[column_label] for row in query["rows"]))
    cells = {(row[row_label], row[column_label]): row[values[0]] for row in query["rows"]}
    if len(cells) < len(query["rows"]) or row_label in names or not all(names):
        return None
    source = {c["name"]: c for c in query["columns"]}
    kind = source[values[0]].get("type")
    measured: dict[str, set[str]] = {}
    for row, unit in zip(query["table"], query["units"], strict=False):
        measured.setdefault(row[column_label], set()).update([unit] if unit else [])
    # A mixed value turns into a column per measure, each of the one unit its rows share.
    if kind == "mixed" and any(len(measured.get(name, ())) > 1 for name in names):
        return None
    label = {"name": row_label, "label": source[row_label]["label"], "role": "label"}
    columns = [{**label, "type": source[row_label].get("type")}] + [
        {"name": name, "label": name, "role": "value", "type": _measure(kind, measured, name)}
        for name in names
    ]
    rows = [
        {row_label: item, **{name: cells.get((item, name), "") for name in names}}
        for item in dict.fromkeys(row[row_label] for row in query["rows"])
    ]
    dataset = _dataset(f"{query['key']}_by_{column_label}", columns, rows, query["truncated"])
    dataset["rows"] = _ranked(columns, rows)
    return dataset


def _measure(kind: str | None, measured: dict[str, set[str]], name: str) -> str | None:
    found = measured.get(name) or set()
    return next(iter(found)) if kind == "mixed" and len(found) == 1 else kind


def by_period(query: dict) -> dict | None:
    """A query whose value columns are periods, turned to one row per period for a line chart."""
    periods = [c for c in query["columns"] if c["role"] == "value" and c.get("period")]
    if len(periods) < 2 or len({c["period"] for c in periods}) < len(periods):
        return None
    telling = _telling(query) or [c["name"] for c in query["columns"] if c["role"] == "label"][:1]
    names = [" · ".join(row[n] for n in telling) for row in query["rows"]]
    if not names or not all(names) or len(set(names)) < len(names) or "period" in names:
        return None
    # The series keep their periods' type when every period column shares one.
    kinds = {c.get("type") for c in periods}
    kind = kinds.pop() if len(kinds) == 1 else None
    columns = [{"name": "period", "label": "Period", "role": "label", "type": "period"}] + [
        {"name": name, "label": name, "role": "value", "type": kind} for name in names
    ]
    rows = [
        {
            "period": c["period"],
            **{n: row[c["name"]] for n, row in zip(names, query["rows"], strict=True)},
        }
        for c in periods
    ]
    return _dataset(f"{query['key']}_periods", columns, rows, query["truncated"])


def is_number(text: object) -> bool:
    return isinstance(text, str) and bool(re.fullmatch(r"-?\d+(?:\.\d+)?", text))


def brief(queries: dict[str, dict]) -> list[dict[str, Any]]:
    """What the visual agent reads of each query: columns, profile and its rows as text."""
    return [
        {
            "path": f"/{query['key']}",
            "table_path": f"/{query['key']}_table",
            "columns": query["columns"],
            "profile": query["profile"],
            "rows": query["table"][:30],
            "row_count": len(query["rows"]),
            "truncated": query["truncated"],
        }
        for query in queries.values()
    ]


def with_turns(queries: dict[str, dict]) -> dict[str, dict]:
    """The queries, each followed by its rows turned by period or by its second label."""
    found = {}
    for key, query in queries.items():
        found[key] = query
        for turned in (by_period(query), across(query)):
            if turned:
                found[turned["key"]] = turned
    return found
