"""Bind a declared visual question to query evidence and compile its render spec."""

import json
import re
from difflib import get_close_matches
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

from knowledge_assistant.tables.agent import TableSession
from knowledge_assistant.tables.structure import NUMERIC_TYPES, PERIOD, Quantity
from knowledge_assistant.visualizations import design
from knowledge_assistant.visualizations.generate import figure
from knowledge_assistant.visualizations.matrix import render_matrix
from knowledge_assistant.visualizations.models import FigureRefused

Task = Literal["compare", "trend", "share", "breakdown", "table"]
Form = Literal["bar", "line", "table"]
DESCENDING = re.compile(r"\b(largest first|highest first|descending|dari (yang )?terbesar)\b", re.I)


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=450)
    task: Task
    sql: str = Field(min_length=1, max_length=4000)
    x: str | None = Field(default=None, max_length=100)
    y: list[str] = Field(min_length=1, max_length=5)
    series: str | None = Field(default=None, max_length=100)
    focus: list[str] = Field(default_factory=list, max_length=5)
    form: Form | None = None
    types: dict[str, Quantity] = Field(default_factory=dict, max_length=5)
    title: str | None = Field(default=None, max_length=100)


class Overview(BaseModel):
    model_config = ConfigDict(extra="forbid")
    views: list[View] = Field(min_length=2, max_length=3)


REQUEST = TypeAdapter(View | Overview)
TOOL = {
    "name": "Visualize",
    "description": "A visual answer from one SELECT, or two or three views for an overview.",
    "parameters": {"type": "object", **REQUEST.json_schema()},
}


def _reject(reason: str) -> None:
    raise FigureRefused(reason)


def _fields(view: View, result: dict) -> tuple[dict, list]:
    columns = {column["name"]: (at, column) for at, column in enumerate(result["columns"])}
    wanted = [name for name in [view.x, *view.y, view.series] if name is not None]
    if len(set(wanted)) != len(wanted) or any(name not in columns for name in wanted):
        _reject(f"Select distinct fields from the query columns {', '.join(columns)}.")
    if any(columns[name][1].get("kind") == "other" for name in wanted):
        _reject(
            "Select actual source columns for a row projection, without replacing their values."
        )
    return columns, result["rows"]


def _shown(
    row: list, column: dict, companions: dict[str, int], value: object
) -> tuple[str, object]:
    at = companions.get(f"{column.get('stored')}_shown")
    text = row[at] if at is not None else None
    if isinstance(value, (int, float)) and isinstance(text, str):
        try:
            shown_value = float(text.strip().rstrip("%").replace(",", ""))
            if abs(shown_value - value) <= max(0.051, abs(value) * 0.00001) or text.endswith("%"):
                return text, shown_value
        except ValueError:
            pass
    return str(text if text is not None else value if value is not None else ""), value


def _point(row: list, at: int, meta: dict, coords: tuple[dict, int | None]) -> dict:
    companions, row_at = coords
    label, value = _shown(row, meta, companions, row[at])
    cell = f"{meta['letter']}{row[row_at]}" if meta.get("letter") and row_at is not None else None
    return {"value": value, "shown": label, "cell": cell}


def _bound_rows(
    view: View, result: dict, rows: list, columns: dict, allow_hidden: bool
) -> list[tuple[list, dict]]:
    row_at = next((at for at, col in columns.values() if col.get("kind") == "row"), None)
    if not allow_hidden and any(
        columns[name][1].get("hidden") for name in [view.x, *view.y, view.series] if name
    ):
        _reject(
            "The result uses a hidden column. Available visible fields are "
            + ", ".join(n for n, (_, col) in columns.items() if not col.get("hidden"))
            + "."
        )
    found = [
        (row, result["row_meta"].get(str(row[row_at]), {})) if row_at is not None else (row, {})
        for row in rows
    ]
    return found if allow_hidden else [(row, meta) for row, meta in found if not meta.get("hidden")]


def _parts(
    view: View, columns: dict, bound: list[tuple[list, dict]]
) -> tuple[list[str], list[dict], list[str], dict]:
    datatable = view.task == "table" or view.form == "table"
    axis = (columns[name][1].get("type") for name in [view.x, view.series] if name)
    if not datatable and any(kind not in {"period", "ordinal", "category"} for kind in axis):
        _reject(
            "Use a category, ordered label or period on the axis. A text field can go in a table."
        )
    x_at = columns[view.x][0] if view.x else None
    series_at = columns[view.series][0] if view.series else None
    metadata = [columns[name] for name in view.y]
    if not datatable and any(col.get("type") not in NUMERIC_TYPES for _, col in metadata):
        _reject(
            "Chart value fields must be numeric. Available fields are " + ", ".join(columns) + "."
        )
    row_at = next((at for at, col in columns.values() if col.get("kind") == "row"), None)
    shown = {col["stored"]: at for at, col in columns.values() if col["kind"] == "shown"}
    records: dict[tuple[str, str], list[dict]] = {}
    units: list[set[str]] = [set() for _ in metadata]
    references: set[str] = set()
    whole = {}
    for row, status in bound:
        item = str(row[x_at]) if x_at is not None and row[x_at] is not None else "Value"
        group = str(row[series_at]) if series_at is not None and row[series_at] is not None else ""
        points = [_point(row, at, col, (shown, row_at)) for at, col in metadata]
        total = status.get("kind") == "total" or (
            status.get("kind") == "subtotal"
            and (view.task in {"share", "breakdown"} or status.get("group") != item)
        )
        focused_total = item.casefold() in {focus.casefold() for focus in view.focus}
        if total and not focused_total and not datatable and view.task != "trend" and view.x:
            if len(points) == 1 and (status.get("kind") == "total" or view.task == "breakdown"):
                whole = {"name": item, **points[0]}
            references.add(item)
            continue
        if (item, group) in records:
            _reject(
                f"The label {item!r} belongs to two rows. Include a field that distinguishes them."
            )
        records[item, group] = points
        for index, (_, col) in enumerate(metadata):
            semantic = col.get("type")
            if col.get("stored") is None and semantic == "measure":
                semantic = view.types.get(col["name"], "measure")
            unit = (
                (status.get("unit") or "mixed")
                if semantic == "mixed"
                else col.get("unit") or semantic
            )
            units[index].add(unit)
    labels = list(dict.fromkeys(item for item, _ in records))
    groups = list(dict.fromkeys(group for _, group in records))
    distinct = set().union(*units)
    if not datatable and records and (len(distinct) != 1 or "mixed" in distinct):
        _reject(
            "Use one known unit in a chart. The result contains "
            + ", ".join(sorted(distinct))
            + "."
        )
    blank = {"value": None, "shown": "", "cell": None}
    tracks = [
        {
            "name": f"{group} · {col['label']}"
            if group and len(metadata) > 1
            else group or col["label"],
            "period": col.get("period"),
            "unit": next(iter(units[at]), "") if len(units[at]) == 1 else "",
            "points": [
                records[item, group][at] if (item, group) in records else blank for item in labels
            ],
        }
        for group in groups
        for at, (_, col) in enumerate(metadata)
    ]
    return labels, tracks, sorted(references), whole


def _wide_trend(items: list[str], tracks: list[dict]) -> tuple[list[str], list[dict]]:
    return [track["period"] for track in tracks], [
        {
            "name": name,
            "unit": tracks[0]["unit"],
            "points": [track["points"][at] for track in tracks],
        }
        for at, name in enumerate(items)
    ]


def _focus(view: View, choices: list[str]) -> None:
    labels = {choice.casefold(): choice for choice in choices}
    for focus in view.focus:
        if focus.casefold() not in labels:
            near = get_close_matches(focus.casefold(), labels, n=5, cutoff=0.25)
            options = ", ".join([labels[name] for name in near] or choices[:8])
            _reject(f"Focus {focus!r} is missing. Available labels include {options}.")


def _periods(items: list[str], periods: set[str], question: str, trend: bool) -> None:
    requested = set(PERIOD.findall(question))
    visible = set(items) if trend else periods
    if requested and visible and not requested <= visible:
        _reject(
            "Requested periods are absent. Available periods include "
            + ", ".join(sorted(periods))
            + "."
        )
    if not trend:
        return
    if len(items) < 3:
        _reject(
            "A trend needs three periods. Available periods include "
            + ", ".join(sorted(periods))
            + "."
        )
    low, high = min(items, key=design.order), max(items, key=design.order)
    skipped = sorted(
        p for p in periods - set(items) if design.order(low) < design.order(p) < design.order(high)
    )
    if skipped:
        _reject("Include the intermediate periods " + ", ".join(skipped) + ".")


def _quality(
    view: View,
    items: list[str],
    tracks: list[dict],
    whole: float | None,
    card: dict,
    overview: bool,
) -> float | None:
    if not items or not tracks:
        _reject(
            "The query has no visible rows. Available labels include "
            + ", ".join(card.get("row_labels", [])[:12])
            + "."
        )
    if view.task == "table" or view.form == "table":
        if len(items) > 50:
            _reject("The table has more than 50 rows. Limit the query to the rows needed.")
        return whole
    if len(items) == 1 and len(tracks) < 2 and not (overview and view.x is None):
        _reject(
            f"The filter leaves {items[0]} only. Use a breakdown if its components exist or "
            "keep the comparison set with that item as focus. Available rows include "
            + ", ".join(card.get("row_labels", [])[:30])
            + "."
        )
    if len(tracks) > 5 or not all(
        any(isinstance(point["value"], (int, float)) for point in track["points"])
        for track in tracks
    ):
        _reject("Use up to five series, each with numerical values.")
    if view.task == "share":
        whole = whole or (100 if tracks[0]["unit"] == "percent" else None)
        sums = [sum(point["value"] or 0 for point in track["points"]) for track in tracks]
        if not whole or any(abs(total - whole) > max(0.05 * len(items), 0.001) for total in sums):
            _reject(
                "The displayed parts do not add up to a known whole. Use compare for these rows."
            )
    return whole


def _cell_addresses(view: View, columns: dict, bound: list[tuple[list, dict]]) -> dict[str, str]:
    at, column = columns[view.x]
    row_at = next((i for i, col in columns.values() if col["kind"] == "row"), None)
    if row_at is None or not column.get("letter"):
        return {}
    return {str(row[at]): f"{column['letter']}{row[row_at]}" for row, _ in bound}


def _table_ref(alias: str, doc: dict, table: dict) -> dict:
    return {
        "alias": alias,
        "document_id": str(doc.get("_id") or doc.get("document_id")),
        "table": table.get("table"),
        "chunk_id": (table.get("passage") or {}).get("chunk_id"),
        "passage_index": table.get("passage_index"),
    }


def _compile(
    view: View,
    result: dict,
    offered: list[tuple[str, dict, dict]],
    refs: list[int],
    overview: bool,
    question: str,
) -> dict:
    columns, rows = _fields(view, result)
    card = offered[0][2]
    if result.get("truncated"):
        _reject("The query result was truncated. Narrow the result before drawing.")
    bound = _bound_rows(
        view, result, rows, columns, bool(re.search(r"\b(hidden|tersembunyi)\b", question, re.I))
    )
    items, tracks, references, reference = _parts(view, columns, bound)
    trend = view.task == "trend" or view.form == "line"
    periods = bool(tracks) and all(track.get("period") for track in tracks)
    ordered = view.x is not None and columns[view.x][1].get("type") in {"period", "ordinal"}
    if trend and periods:
        items, tracks = _wide_trend(items, tracks)
    elif trend and (view.x is None or columns[view.x][1].get("type") != "period"):
        _reject("Use an ordered period field, or select the stored columns for each period.")
    whole = _quality(view, items, tracks, reference.get("value"), card, overview)
    choices = [*items, *(track["name"] for track in tracks)]
    if view.task in {"breakdown", "table"}:
        choices.extend(meta["group"] for _, meta in bound if meta.get("group"))
        choices.extend(
            str(row[at])
            for row, _ in bound
            for at, col in columns.values()
            if col["kind"] == "label" and row[at]
        )
    _focus(view, choices)
    selected = {
        column["period"] for _, column in (columns[name] for name in view.y) if column.get("period")
    }
    available = {col["period"] for col in card.get("columns", []) if col.get("period")}
    _periods(items, available if trend else selected, view.question, trend)
    if not trend and periods:
        tracks.sort(key=lambda track: design.order(track["period"]))
    render = design.design(
        view.task, view.form, items, tracks, view.focus, ordered=ordered, periods=periods
    )
    addresses = _cell_addresses(view, columns, bound) if view.x and not trend else {}
    if addresses:
        render["item_cells"] = [addresses.get(label) for label in render["items"]]
    value = columns[view.y[0]][1]
    unit = tracks[0]["unit"] if all(track["unit"] == tracks[0]["unit"] for track in tracks) else ""
    measures = [
        {row[at] for row, _ in bound if row[at]}
        for name, (at, col) in columns.items()
        if name not in {view.x, view.series} and col["kind"] == "label"
    ]
    single = [str(next(iter(found))) for found in measures if len(found) == 1]
    label = single[-1] if single and value.get("type") == "mixed" else value["label"]
    x_label = columns[view.x][1]["label"] if view.x else ""
    span = render["items"] if trend else [line["period"] for line in tracks if line.get("period")]
    scope = "–".join(dict.fromkeys(span[:1] + span[-1:]))
    scope = scope if scope != label else ""
    title = " · ".join(filter(None, [f"{label} by {x_label}" if x_label else label, scope]))[:160]
    cite = " · ".join(
        f"[{n}] {doc['filename']}, {table.get('worksheet') or 'p. ' + str(table.get('page'))}"
        for n, (_, doc, table) in zip(refs, offered, strict=True)
    )
    clip = f"{len(render['items'])} of {len(items)}" if render["omitted"] else None
    caption = " · ".join(
        filter(
            None, [f"{label} ({unit})" if unit and unit != "measure" else label, scope, cite, clip]
        )
    )
    facts = design.facts(render, view.task, view.focus, whole)
    if overview and view.title:
        numbers = re.compile(r"\d+(?:[.,]\d+)?")
        if not set(numbers.findall(view.title)) <= set(numbers.findall(json.dumps(facts))):
            _reject("Use only numbers from this view in its title.")
        title = view.title
    if overview and view.x is None and len(items) == 1 and render["form"] != "table":
        render.update(form="stat", stat_change=design.stat_change(tracks))
        facts.extend([render["stat_change"]] if render["stat_change"] else [])
    return {
        **render,
        "title": title,
        "caption": caption,
        "x_label": x_label,
        "unit": unit,
        "reference": {
            "name": "Whole",
            **reference,
            "labels": references,
            "value": whole,
            "item_cell": addresses.get(reference.get("name")),
        }
        if references or whole
        else None,
        "sources": refs,
        "facts": facts,
        "state": {
            **view.model_dump(exclude_defaults=True),
            "tables": [_table_ref(*table) for table in offered],
            "items": items[:30],
            "form": render["form"],
        },
    }


async def _run(
    view: View,
    session: TableSession,
    sources: list[dict],
    question: str,
    overview: bool,
    prior: dict,
    whole_row: int | None = None,
) -> dict:
    results: dict = {}
    next_source = len(sources) + 1
    reply, added, bad = await session.run_sql({"sql": view.sql}, results, next_source)
    if bad or not added:
        options = [
            f"{alias} ({', '.join(col['name'] for col in card['columns'])})"
            for alias, (_, card) in session.offered.items()
        ]
        reason = reply if bad else "Select an offered source table."
        _reject(f"{reason} Available tables include " + " and ".join(options) + ".")
    result = results[added[0]["result_key"]]
    aliases = json.loads(reply)["tables"]
    offered = [(alias, *session.offered[alias]) for alias in aliases]
    if (
        prior
        and view.task == "compare"
        and view.form in {None, "bar"}
        and not view.series
        and len(view.y) == 1
        and len(offered) == 1
        and [_table_ref(*offered[0])] == prior["tables"]
    ):
        parts = await session.ranked_parts(aliases[0], result, view.x, view.y[0], prior["items"])
        if parts is not None:
            number, fields = parts
            corrected = view.model_copy(update={"task": "breakdown", **fields})
            return await _run(corrected, session, sources, question, overview, {}, number)
    if whole_row is not None:
        result["row_meta"][str(whole_row)]["kind"] = "subtotal"
    numbers = list(range(next_source, next_source + len(added)))
    sources.extend(
        {key: value for key, value in item.items() if key not in {"result_key", "related_sources"}}
        for item in added
    )
    return _compile(view, result, offered, numbers, overview, question)


async def visualize(
    args: dict,
    session: TableSession,
    sources: list[dict],
    question: str,
    current: list[dict] | None = None,
) -> dict:
    try:
        request = REQUEST.validate_python(args)
    except ValidationError as error:
        raise FigureRefused(
            "Supply a visual question, task, SELECT and value columns, or two to three views."
        ) from error
    overview = isinstance(request, Overview)
    views = request.views if overview else [request]
    prior = (
        current[0]
        if not overview
        and current
        and len(current) == 1
        and current[0].get("task") == "compare"
        and DESCENDING.search(question)
        else {}
    )
    rendered = [await _run(view, session, sources, question, overview, prior) for view in views]
    return figure(question[:160] if overview else rendered[0]["title"], rendered)


def compare(args: dict, sources: list[dict]) -> dict:
    view = render_matrix(args, sources)
    return figure(view["title"], [view])
