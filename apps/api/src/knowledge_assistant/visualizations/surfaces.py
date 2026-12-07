"""A visual answer's A2UI surface: its data filled from the answer's queries, and its checks."""

import math
import re
from collections.abc import Iterator
from typing import Any

import jsonschema

from knowledge_assistant.documents import number_formats

A2UI_VERSION = "1.0"
ACTIVITY_TYPE = "generative-ui-surface"
CHAT_TARGET = "chat"
ROOT = "root"
# The share of the largest value that bars from zero must span for their lengths to differ visibly.
VISIBLE_SPREAD = 0.05
# Parts a pie or donut shows at most, beyond which slices can't be told apart.
MAX_SLICES = 6
ENVELOPE = {"id", "component", "accessibility", "catalogId", "metadata"}
# Inputs whose bound value the reader sets, so the number they start from is no claim.
INPUTS = {"TextField", "Slider", "Select", "SegmentedControl", "RadioGroup"}
NUMBER = re.compile(r"-?\d[\d,]*(?:\.\d+)?")


class SurfaceRefused(ValueError):
    """A surface the checks refuse, with every reason the visual agent can correct."""


def _plain(value: object, places: int | None) -> object:
    """A value as chart data: numbers at the decimals their column shows, without grouping."""
    if isinstance(value, bool) or not isinstance(value, int | float):
        return "" if value is None else str(value)
    if isinstance(value, float) and not math.isfinite(value):
        return ""
    digits = places if places is not None else number_formats.places(float(value))
    return f"{value:.{digits}f}" if isinstance(value, float) or digits else str(value)


def _grouped(text: object) -> str:
    """A number's chart text grouped by thousands for a table, and any other text as it is."""
    if not isinstance(text, str) or not re.fullmatch(r"-?\d+(?:\.\d+)?", text):
        return str(text)
    whole, _, decimals = text.partition(".")
    return f"{int(whole):,}" + (f".{decimals}" if decimals else "")


def _profile(
    columns: list[dict], rows: list[dict], units: list[str | None] | None = None
) -> dict[str, dict]:
    """Each value column's range, and a mixed column's units, which choose a form and an axis."""
    profile = {}
    for column in columns:
        values = [float(row[column["name"]]) for row in rows if _is_number(row[column["name"]])]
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
                **({"period": c["period"]} if c.get("period") else {}),
            }
            for c in columns
        ],
        "rows": rows,
        "table": [{name: _grouped(text) for name, text in row.items()} for row in rows],
        "profile": _profile(columns, rows, units),
        "truncated": truncated,
    }


def prepared(found: dict) -> dict:
    """A query result as the visual agent and the surface's data model read it."""
    columns = [c for c in found["columns"] if c["role"] not in ("row", "meta", "shown")]
    names = [c["name"] for c in found["columns"]]
    rows = [
        {c["name"]: _plain(row[names.index(c["name"])], _places(c, row, names)) for c in columns}
        for row in found["rows"]
    ]
    at = names.index("_row") if "_row" in names else None
    meta = found.get("row_meta") or {}
    units = (
        [(meta.get(str(row[at])) or {}).get("unit") for row in found["rows"]]
        if at is not None
        else None
    )
    return _dataset(found["key"], columns, rows, bool(found.get("truncated")), units)


def _places(column: dict, row: list, names: list[str]) -> int | None:
    """The decimals a cell shows: its displayed text's in a mixed column, else its column's."""
    if column.get("type") != "mixed":
        return column.get("places")
    shown = f"{column['name']}_shown"
    text = row[names.index(shown)] if shown in names else None
    if isinstance(text, str) and re.search(r"\d", text):
        return len(re.sub(r"[^\d.]", "", text).partition(".")[2])
    return None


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
    labels = {c["name"]: c["label"] for c in query["columns"]}
    columns = [{"name": row_label, "label": labels[row_label], "role": "label"}] + [
        {"name": name, "label": name, "role": "value"} for name in names
    ]
    rows = [
        {row_label: item, **{name: cells.get((item, name), "") for name in names}}
        for item in dict.fromkeys(row[row_label] for row in query["rows"])
    ]
    return _dataset(f"{query['key']}_by_{column_label}", columns, rows, query["truncated"])


def by_period(query: dict) -> dict | None:
    """A query whose value columns are periods, turned to one row per period for a line chart."""
    periods = [c for c in query["columns"] if c["role"] == "value" and c.get("period")]
    if len(periods) < 2 or len({c["period"] for c in periods}) < len(periods):
        return None
    telling = _telling(query) or [c["name"] for c in query["columns"] if c["role"] == "label"][:1]
    names = [" · ".join(row[n] for n in telling) for row in query["rows"]]
    if not names or not all(names) or len(set(names)) < len(names) or "period" in names:
        return None
    columns = [{"name": "period", "label": "Period", "role": "label"}] + [
        {"name": name, "label": name, "role": "value"} for name in names
    ]
    rows = [
        {
            "period": c["period"],
            **{n: row[c["name"]] for n, row in zip(names, query["rows"], strict=True)},
        }
        for c in periods
    ]
    return _dataset(f"{query['key']}_periods", columns, rows, query["truncated"])


def _is_number(text: object) -> bool:
    return isinstance(text, str) and bool(re.fullmatch(r"-?\d+(?:\.\d+)?", text))


def numbers_in(text: str) -> set[str]:
    """The numbers a text writes, without grouping, as a surface's literals are compared by."""
    return {found.replace(",", "") for found in NUMBER.findall(text)}


def _values(node: object) -> Iterator[object]:
    """Every value inside a prop, nested lists and objects included."""
    yield node
    if isinstance(node, dict):
        for value in node.values():
            yield from _values(value)
    elif isinstance(node, list):
        for value in node:
            yield from _values(value)


def _bound(value: object) -> bool:
    return isinstance(value, dict) and "@path" in value


def _dynamic(value: object) -> bool:
    return isinstance(value, dict) and ("@path" in value or "@call" in value)


def _components(operations: list[dict]) -> tuple[str, list[dict], dict, list[str]]:
    """The surface's id, its components, the data model it starts with and structural faults."""
    faults: list[str] = []
    if not operations or "createSurface" not in operations[0]:
        raise SurfaceRefused("Start with one createSurface operation.")
    create = operations[0]["createSurface"]
    surface_id = create.get("surfaceId")
    components = list(create.get("components") or [])
    model = dict(create.get("dataModel") or {})
    for operation in operations:
        if operation.get("version") != A2UI_VERSION:
            faults.append('Give every operation "version":"1.0".')
    for operation in operations[1:]:
        if "updateComponents" in operation:
            update = operation["updateComponents"]
            components += update.get("components") or []
        elif "updateDataModel" in operation:
            update = operation["updateDataModel"]
            if update.get("path", "").count("/") == 1:
                model[update["path"][1:]] = update.get("value")
        else:
            faults.append("Use only createSurface, updateComponents and updateDataModel.")
            continue
        if update.get("surfaceId") != surface_id:
            faults.append("Every operation must name the surface the createSurface opened.")
    return surface_id, components, model, faults


def _catalog_faults(node: dict, entry: dict) -> list[str]:
    """A component's props checked against its catalog schema, bound values left to the client."""
    schema = entry.get("props") or {}
    known = set(schema.get("properties") or {}) | set(entry.get("slots") or {}) | ENVELOPE
    known |= set(entry.get("events") or {})
    faults = [f"{node['component']} has no prop {key}." for key in node if key not in known]
    for key, value in node.items():
        prop = (schema.get("properties") or {}).get(key)
        if prop is None or _dynamic(value):
            continue
        try:
            jsonschema.validate(value, prop)
        except jsonschema.ValidationError as error:
            faults.append(f"{node['component']} {key}: {error.message}")
    return faults


def _references(node: dict, entry: dict) -> list[str]:
    """The component ids a node's slots name."""
    found: list[str] = []
    for slot in entry.get("slots") or {}:
        value = node.get(slot)
        if isinstance(value, str):
            found.append(value)
        elif isinstance(value, list):
            found += [item for item in value if isinstance(item, str)]
        elif isinstance(value, dict) and "componentId" in value:
            found.append(value["componentId"])
    for tab in node.get("tabs") or []:
        if isinstance(tab, dict) and isinstance(tab.get("child"), str):
            found.append(tab["child"])
    return found


def _chart_faults(node: dict, queries: dict[str, dict]) -> list[str]:
    """An honest chart: drawn from one query, from zero for bars and areas, with visible gaps."""
    data = node.get("data")
    key = data.get("@path", "")[1:] if isinstance(data, dict) else ""
    if key not in queries:
        return ['Bind a Chart\'s data to one query: "data":{"@path":"/<query key>"}.']
    query = queries[key]
    names = {column["name"] for column in query["columns"]}
    series = [s if isinstance(s, str) else s.get("key") for s in node.get("series") or []]
    faults = [
        f"The query {key} has no column {name}."
        for name in [node.get("xKey"), *series]
        if name and name not in names
    ]
    form = node.get("chartType", "bar")
    if form in ("bar", "area"):
        low = (node.get("yAxis") or {}).get("min")
        if low is None or low > 0:
            faults.append(
                f"A {form} chart's length is its value: set yAxis.min to 0, or show values that "
                "differ little as a line or scatter with a fitted axis."
            )
        spreads = [query["profile"][s]["spread"] for s in series if s in query["profile"]]
        # Equal values look alike because they are, so only a small difference is refused.
        if spreads and 0 < max(spreads) < VISIBLE_SPREAD:
            faults.append(
                f"From zero, these {form}s would look alike: draw a line or scatter with a fitted "
                "yAxis, or chart each value's difference from a reference."
            )
    for name in series:
        units = (query["profile"].get(name) or {}).get("units") or []
        if len(units) > 1:
            faults.append(
                f"{name} holds {' and '.join(units)} rows: chart rows of one unit, from a query "
                "filtered on row_unit."
            )
    if node.get("stacked") and (total := _total_series(query["rows"], series)):
        faults.append(f"{total} is the sum of the other series: stacking it counts them twice.")
    if form in ("pie", "donut") and len(query["rows"]) > MAX_SLICES:
        faults.append(f"A {form} shows up to {MAX_SLICES} parts: use a bar chart.")
    return faults


def _total_series(rows: list[dict], series: list[str]) -> str | None:
    """A stacked series whose every value is the sum of the others, within their rounding."""
    for total in series:
        parts = [s for s in series if s != total]
        sums = [[row.get(name, "") for name in [total, *parts]] for row in rows]
        if parts and sums and all(all(_is_number(v) for v in values) for values in sums):
            # Each rounded part may be off by half its last digit.
            slack = [sum(0.5 * 10 ** -len(v.partition(".")[2]) for v in values) for values in sums]
            gaps = [abs(float(v[0]) - sum(map(float, v[1:]))) for v in sums]
            if all(gap <= room + 1e-9 for gap, room in zip(gaps, slack, strict=True)):
                return total
    return None


def _claims(node: object, formula: bool = False) -> Iterator[str]:
    """The numbers a value states: those in its text and a formula's constants, not its sizes."""
    if isinstance(node, str) and not node.startswith("/"):
        yield from numbers_in(node)
    elif isinstance(node, int | float) and not isinstance(node, bool) and formula:
        yield f"{node:g}"
    elif isinstance(node, dict):
        inside = formula or "@call" in node
        for key, value in node.items():
            if key not in ("@path", "@call"):
                yield from _claims(value, inside)
    elif isinstance(node, list):
        for value in node:
            yield from _claims(value, formula)


def _number_faults(nodes: list[dict], model: dict, allowed: set[str]) -> list[str]:
    """Numbers the surface states itself, which must come from the answer's evidence."""
    bound = {
        node["value"]["@path"][1:]
        for node in nodes
        if node["component"] in INPUTS and _bound(node.get("value"))
    }
    written = {
        n
        for node in nodes
        for key, value in node.items()
        if key not in ENVELOPE
        for n in _claims(value)
    }
    written |= {n for key, value in model.items() if key not in bound for n in _claims(value, True)}
    # A power of ten scales a formula's result, as percent and rounding do.
    stray = sorted(n for n in written - allowed if not re.fullmatch(r"10*", n) and n != "0")
    if not stray:
        return []
    return [f"Write no number that the queries and sources lack: {', '.join(stray[:8])}."]


def _node_faults(nodes: list[dict], catalog: dict, queries: dict[str, dict]) -> list[str]:
    """Each component against the catalog, its slots against the surface, and its charts."""
    entries = catalog.get("components") or {}
    ids = [node.get("id") for node in nodes]
    faults = [] if ROOT in ids else ['Give the surface a component with id "root".']
    if len(set(ids)) != len(ids):
        faults.append("Give every component its own id.")
    for node in nodes:
        entry = entries.get(node.get("component"))
        if entry is None:
            faults.append(f"{node.get('component')} is not in the catalog.")
            continue
        faults += _catalog_faults(node, entry)
        missing = [ref for ref in _references(node, entry) if ref not in ids]
        faults += [f"{node['id']} names a missing component {ref}." for ref in missing]
        if node["component"] == "Chart":
            faults += _chart_faults(node, queries)
    return faults


def _roots(nodes: list[dict]) -> set[str]:
    """The top-level data model keys the surface binds or repeats a template over."""
    values = [v for node in nodes for v in _values(node) if isinstance(v, dict)]
    paths = [v["@path"] for v in values if _bound(v)]
    paths += [v["path"] for v in values if "componentId" in v and "path" in v]
    return {p[1:].split("/")[0] for p in paths if isinstance(p, str) and p.startswith("/")}


def checked(
    operations: list[dict], catalog: dict, queries: dict[str, dict], allowed: set[str]
) -> list[dict]:
    """The operations with the queries' data filled in, or SurfaceRefused with every fault."""
    _, nodes, model, faults = _components(operations)
    faults += _node_faults(nodes, catalog, queries)
    roots = _roots(nodes)
    used = {root.removesuffix("_table") for root in roots} & set(queries)
    own = {k: v for k, v in model.items() if k.removesuffix("_table") not in queries}
    unset = sorted(r for r in roots if r.removesuffix("_table") not in queries and r not in own)
    faults += [f"/{root} is bound but neither a query nor set in dataModel." for root in unset]
    faults += _number_faults(nodes, own, allowed)
    if faults:
        raise SurfaceRefused(" ".join(dict.fromkeys(faults)))
    filled = {key: queries[key]["rows"] for key in used}
    filled |= {f"{key}_table": queries[key]["table"] for key in used}
    create = {**operations[0]["createSurface"], "dataModel": {**own, **filled}}
    return [{**operations[0], "createSurface": create}, *operations[1:]]


def activity(operations: list[dict], catalog_id: str) -> dict:
    """The surface as CopilotKit's chat renders it: one activity holding every operation."""
    surface_id = operations[0]["createSurface"]["surfaceId"]
    create = {**operations[0]["createSurface"], "catalogId": catalog_id}
    return {
        "id": f"genui:{surface_id}",
        "role": "activity",
        "activityType": ACTIVITY_TYPE,
        "content": {
            "surfaceId": surface_id,
            "target": CHAT_TARGET,
            "catalogId": catalog_id,
            "operations": [{**operations[0], "createSurface": create}, *operations[1:]],
            "status": "ready",
            "rejected": [],
        },
    }


def allowed_numbers(queries: dict[str, dict], texts: list[str]) -> set[str]:
    """The numbers a surface may write: those of its queries, cited passages and question."""
    found: set[str] = set()
    for query in queries.values():
        for column in query["columns"]:
            found |= numbers_in(f"{column['label']} {column.get('period', '')}")
        for row in query["rows"]:
            for value in row.values():
                found |= numbers_in(str(value))
    for text in texts:
        found |= numbers_in(text)
    return found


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
