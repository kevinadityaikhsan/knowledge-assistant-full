"""Query results as the visual agent reads them and a surface's data model holds them."""

import math
import re
from typing import Any

from knowledge_assistant.documents import number_formats
from knowledge_assistant.tables import display


def _plain(value: object, places: int | None) -> object:
    """A value as chart data: numbers at the decimals their column shows, without grouping."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "" if value is None else str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    digits = places if places is not None else number_formats.places(float(value))
    return f"{value:.{digits}f}" if isinstance(value, float) or digits else str(value)


def chart_rows(query: dict) -> list[dict]:
    """A query's rows to plot, with each value's text, each row's name and the columns' labels."""
    values = {column["name"] for column in query["columns"] if column["role"] == "value"}
    telling = [column["name"] for column in _telling(query["columns"], query["rows"])]
    rows = [
        {name: _number(text) if name in values else text for name, text in row.items()}
        | {f"{name}_shown": _grouped(text) for name, text in row.items() if name in values}
        | {"_name": " · ".join(dict.fromkeys(row[name] for name in telling if row[name]))}
        for row in query["rows"]
    ]
    labels = {c["name"]: _title(c, query["profile"]) for c in query["columns"]}
    return [rows[0] | {"_labels": labels}, *rows[1:]] if rows else []


def _title(column: dict, profile: dict) -> str:
    """A column's name for its reader, with its period and unit."""
    name, label = column["name"], column["label"]
    # A column without a label of its own carries its SQL name.
    label = name.replace("_", " ").capitalize() if label == name else label
    title = ", ".join(filter(None, [label, column.get("period")]))
    unit = "%" if column.get("type") == "percent" else profile.get(name, {}).get("unit")
    return f"{title} ({unit})" if unit and f"({unit})" not in title else title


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
                **({"parent": c["parent"]} if c.get("parent") else {}),
            }
            for c in columns
        ],
        "rows": rows,
        "table": [{name: _grouped(text) for name, text in row.items()} for row in rows],
        "profile": _profile(columns, rows, units),
        # Each table row's unit, which a mixed column's turned view gives its own columns.
        "units": units or [],
    }


def prepared(found: dict) -> dict:
    """A query result as the visual agent and the surface's data model read it."""
    letters = {c["letter"]: c["name"] for c in found["columns"] if c.get("letter")}
    columns = [
        {**c, "parent": letters.get(c.get("parent"), "")}
        for c in found["columns"]
        if c["role"] not in ("row", "meta", "shown")
    ]
    names = [c["name"] for c in found["columns"]]
    decimals = display.places(found["columns"], found["rows"], names)
    rows = [
        {
            c["name"]: _plain(row[names.index(c["name"])], places[names.index(c["name"])])
            for c in columns
        }
        for row, places in zip(found["rows"], decimals, strict=True)
    ]
    at = names.index("_row") if "_row" in names else None
    meta = found.get("row_meta") or {}
    units = (
        [(meta.get(str(row[at])) or {}).get("unit") for row in found["rows"]]
        if at is not None
        else None
    )
    dataset = _dataset(found["key"], columns, rows, units)
    # Only the chart rows are named and ranked, so a table keeps the query's labels and order.
    named = _named(columns, rows)
    dataset["rows"] = named if _sorted(found, columns) else _ranked(columns, named)
    dataset["by_unit"] = _by_unit(found, columns, named, units or [])
    return dataset


def _by_unit(
    found: dict, columns: list[dict], rows: list[dict], units: list[str | None]
) -> list[dict]:
    """Rows mixing units as a dataset of each unit's rows, which a chart can put on one axis."""
    distinct = list(dict.fromkeys(unit for unit in units if unit))
    if len(distinct) < 2 or not any(
        c["role"] == "value" and c.get("type") == "mixed" for c in columns
    ):
        return []
    meta, at = found.get("row_meta") or {}, [c["name"] for c in found["columns"]].index("_row")
    total = [(meta.get(str(row[at])) or {}).get("kind") == "total" for row in found["rows"]]
    labels = [c["name"] for c in columns if c["role"] == "label"]
    views = []
    for unit in distinct:
        own = [(row, t) for row, u, t in zip(rows, units, total, strict=True) if u == unit]
        parts = [row for row, is_total in own if not is_total]
        # A total without the name every part has would leave a chart's bar unnamed.
        naming = [name for name in labels if all(row[name] for row in parts)]
        kept = [row for row, t in own if not t or all(row[name] for name in naming)]
        typed = [{**c, "type": unit} if c.get("type") == "mixed" else c for c in columns]
        view = _dataset(f"{found['key']}_{unit}", typed, kept)
        view["rows"] = kept if _sorted(found, columns) else _ranked(typed, kept)
        views += [view] if parts else []
    return views


def _named(columns: list[dict], rows: list[dict]) -> list[dict]:
    """Rows where a group the sheet never divides names itself in its parts' empty column."""
    for column in columns:
        name, parent = column["name"], column["parent"]
        if parent:
            # A divided group's own row is its subtotal, which is no part beside the others.
            divided = {row[parent] for row in rows if row[name]}
            rows = [
                row if row[name] or row[parent] in divided else {**row, name: row[parent]}
                for row in rows
            ]
    return rows


def _telling(columns: list[dict], rows: list[dict]) -> list[dict]:
    """The label columns that tell the rows apart, which a column saying nothing more doesn't."""
    labels = [c for c in columns if c["role"] == "label" and len({r[c["name"]] for r in rows}) > 1]
    # A sheet's own column names its groups better than the group each row carries.
    first: dict[tuple, str] = {}
    for column in sorted(labels, key=lambda c: c["name"] == "row_group"):
        first.setdefault(tuple(row[column["name"]] for row in rows), column["name"])
    labels = [c for c in labels if c["name"] in first.values()]
    implied = set()
    for column in labels:
        if parent := column.get("parent"):
            pairs = {(row[column["name"]], row[parent]) for row in rows}
            if len(pairs) == len({part for part, _ in pairs}):
                implied.add(parent)
    return [c for c in labels if c["name"] not in implied]


def _sorted(found: dict, columns: list[dict]) -> bool:
    """Whether the query sorts its rows by one of its values, an order a reader asked for."""
    values = {c["name"].lower() for c in columns if c["role"] == "value"}
    return found.get("sorted_by") in values


def _ranked(columns: list[dict], rows: list[dict]) -> list[dict]:
    """Rows named by one unordered label, ranked by their first value, other rows as they are."""
    labels = _telling(columns, rows)
    values = [c["name"] for c in columns if c["role"] == "value"]
    if len(labels) != 1 or labels[0].get("type") not in ("category", "text") or not values:
        return rows
    first = values[0]
    return sorted(rows, key=lambda row: -float(row[first]) if is_number(row[first]) else math.inf)


def _varying(query: dict, labels: list[str]) -> list[str]:
    """The only value of a query, or those that one label alone doesn't decide, as a total does."""
    rows = query["rows"]
    values = [c["name"] for c in query["columns"] if c["role"] == "value"]
    if len(values) < 2:
        return values

    def decided(value: str, label: str) -> bool:
        return len({(row[label], row[value]) for row in rows}) == len({row[label] for row in rows})

    return [value for value in values if not any(decided(value, label) for label in labels)]


def across(query: dict) -> list[dict]:
    """A query by two labels, each value turned to a row per period or first label."""
    telling = [c["name"] for c in _telling(query["columns"], query["rows"])]
    values = _varying(query, telling)
    if not values or len(telling) != 2:
        return []
    source = {c["name"]: c for c in query["columns"]}
    # Periods stay the rows, as a line runs over them.
    telling.sort(key=lambda name: source[name].get("type") != "period")
    row_label, column_label = telling
    # A wide table turned once per value would fill the request with views no trend needs.
    if len(values) > 1 and source[row_label].get("type") != "period":
        return []
    turned = [_turned(query, value, row_label, column_label, len(values) > 1) for value in values]
    return [view for view in turned if view]


def _turned(
    query: dict, value: str, row_label: str, column_label: str, several: bool
) -> dict | None:
    """One value of a query with a column per second label, when each pair of labels is one row."""
    source = {c["name"]: c for c in query["columns"]}
    names = list(dict.fromkeys(row[column_label] for row in query["rows"]))
    cells = {(row[row_label], row[column_label]): row[value] for row in query["rows"]}
    if len(cells) < len(query["rows"]) or row_label in names or not all(names):
        return None
    kind = source[value].get("type")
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
    key = f"{query['key']}_{value}" if several else query["key"]
    dataset = _dataset(f"{key}_by_{column_label}", columns, rows)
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
    labels = [c for c in query["columns"] if c["role"] == "label"]
    telling = [c["name"] for c in _telling(labels, query["rows"]) or labels[:1]]
    names = [" · ".join(dict.fromkeys(row[n] for n in telling)) for row in query["rows"]]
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
    return _dataset(f"{query['key']}_periods", columns, rows)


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
        }
        for query in queries.values()
    ]


def with_turns(queries: dict[str, dict]) -> dict[str, dict]:
    """The queries, each with its rows by unit, and each turned by period or by its second label."""
    found = {}
    for query in queries.values():
        for view in (query, *query["by_unit"]):
            found[view["key"]] = view
            for turned in (by_period(view), *across(view)):
                if turned:
                    found[turned["key"]] = turned
    return found
