"""The Visualize call: one query per view, bound through the table session, checked and designed."""

import difflib
import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.tables.agent import TableSession
from knowledge_assistant.tables.sandbox import QueryError
from knowledge_assistant.tables.structure import ColumnType
from knowledge_assistant.visualizations import design as rules
from knowledge_assistant.visualizations.design import Frame, Series
from knowledge_assistant.visualizations.models import MAX_VISUAL_BYTES, VISUAL_TYPE, FigureRefused

TOOL_NAME = "Visualize"
NUMBER = re.compile(r"(?<![\w/])-?\d[\d.,]*(?![\w/])")
STATE_ITEMS = 30
# Last displayed digits per part within which parts still add up to their whole.
ROUNDING = 1.5
LABEL_TYPES = ("category", "ordinal", "period", "text")
FIELDS = ("values", "shown", "cells")


class View(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(max_length=300, description="The question this view answers.")
    task: Literal["compare", "trend", "share", "breakdown", "table"] = Field(
        description="compare: values across items; trend: values across ordered periods; "
        "share: parts of a whole; breakdown: the parts of one item; table: rows to read."
    )
    sql: str = Field(max_length=4000, description="One read-only SELECT over the tables.")
    x: str = Field(max_length=200, description="The result column naming the items or periods.")
    y: list[str] = Field(
        min_length=1,
        max_length=24,
        description="Value columns; for a trend over period columns, those columns in order.",
    )
    series: str | None = Field(None, description="A column whose values become series.")
    focus: list[str] = Field(default_factory=list, max_length=5, description="Items asked about.")
    lowest_first: bool = Field(False, description="True if the question asks for the lowest.")
    form: Literal["bar", "line", "table"] | None = Field(None, description="Only if named.")
    types: dict[str, ColumnType] = Field(default_factory=dict, description="Computed column types.")
    title: str | None = Field(None, max_length=90, description="Overview views: the point.")
    measure: str | None = Field(None, max_length=60, description="What y measure, if periods.")


class Visualize(BaseModel):
    """Draw the visual answer, one query per view."""

    model_config = ConfigDict(extra="forbid")
    views: list[View] = Field(min_length=1, max_length=3, description="1 view; 2-3 for overview.")


TOOL = {
    "name": TOOL_NAME,
    "description": "Draw the answer to a question about table data from one SQL query per view.",
    "parameters": Visualize.model_json_schema(),
}


def _at(found: dict, name: str) -> int:
    return [c["name"] for c in found["columns"]].index(name)


def _shown(number: float, places: int | None) -> str:
    """A computed value at its column's displayed precision, or at most two places otherwise."""
    if number == int(number):
        return f"{int(number):,}"
    if places is not None:
        return f"{number:,.{places}f}"
    return f"{number:,.2f}".rstrip("0").rstrip(".")


def _meta(found: dict, row: list) -> dict:
    at = next((i for i, c in enumerate(found["columns"]) if c["role"] == "row"), None)
    return found["row_meta"].get(str(row[at]), {}) if at is not None else {}


def _read(found: dict, name: str, rows: list[list]) -> Series:
    """A value column's numbers, displayed texts and worksheet cells in the result's row order."""
    column = found["columns"][_at(found, name)]
    shown_name = f"{column['stored']}_shown"
    names = [c["name"] for c in found["columns"]]
    shown_at = names.index(shown_name) if shown_name in names else None
    row_at = next((i for i, c in enumerate(found["columns"]) if c["role"] == "row"), None)
    drawn = Series(column["period"] or column["label"] or name, [], [], [], column["period"])
    for row in rows:
        raw = row[_at(found, name)]
        number = float(raw) if isinstance(raw, int | float) and not isinstance(raw, bool) else None
        text = row[shown_at] if shown_at is not None else None
        fallback = None if number is None else _shown(number, column.get("places"))
        line = row[row_at] if row_at is not None else None
        cell = column.get("letter") and number is not None and isinstance(line, int)
        drawn.values.append(number)
        drawn.shown.append(text or fallback)
        drawn.cells.append(f"{column['letter']}{line}" if cell else None)
    return drawn


def _kind(view: View, found: dict, rows: list[list]) -> tuple[str, str]:
    """The one type and unit of the drawn values, from their columns or each row's unit."""
    columns = {c["name"]: c for c in found["columns"]}
    kinds: dict[str, list[str]] = {}
    for name in view.y:
        kind = columns[name]["type"]
        if kind == "mixed":
            kind = " and ".join(sorted({_meta(found, r).get("unit") or "unknown" for r in rows}))
        kinds.setdefault(kind, []).append(name)
    if len(kinds) > 1 and view.task != "table":
        listed = "; ".join(f"{', '.join(names)}: {kind}" for kind, names in kinds.items())
        raise FigureRefused(f"The values hold different units ({listed}): draw one or two views.")
    kind = next(iter(kinds))
    if " and " in kind and view.task != "table":
        raise FigureRefused(f"The rows hold {kind} values: filter on row_unit, or draw two views.")
    return kind, next((columns[n]["unit"] for n in view.y if columns[n]["unit"]), "")


def _labels(found: dict, rows: list[list], name: str) -> list[str]:
    labels = []
    for row in rows:
        text = str(row[_at(found, name)] or "").strip()
        text = text or ("Total" if _meta(found, row).get("kind") == "total" else "")
        if not text:
            raise FigureRefused(f"A row has no {name}: filter it out or label it in SQL.")
        labels.append(text)
    return labels


def _pivot(view: View, found: dict, rows: list[list], items: list[str]) -> list[Series]:
    if len(view.y) != 1:
        raise FigureRefused("A series column draws one value column: pass one y.")
    drawn, names = _read(found, view.y[0], rows), _labels(found, rows, view.series)
    axis = list(dict.fromkeys(items))
    series = []
    for name in dict.fromkeys(names):
        pairs = enumerate(zip(items, names, strict=True))
        spot = {item: at for at, (item, key) in pairs if key == name}
        picks = [spot.get(item) for item in axis]
        parts = [[None if at is None else getattr(drawn, f)[at] for at in picks] for f in FIELDS]
        series.append(Series(name, *parts))
    return series


def _frame(view: View, found: dict, rows: list[list]) -> tuple[Frame, list[str]]:
    """Items along the axis, the series over them and each item's row kind, pivoting as needed."""
    columns = {c["name"]: c for c in found["columns"]}
    items = _labels(found, rows, view.x)
    kinds = [_meta(found, row).get("kind", "data") for row in rows]
    periods = [columns[name]["period"] for name in view.y]
    kind, unit = _kind(view, found, rows)
    ordered = columns[view.x]["type"] in ("period", "ordinal")
    frame = Frame(view.task, items, ordered, [], kind, unit, list(view.focus), view.form)
    frame.lowest_first = view.lowest_first
    if view.series:
        frame.series = _pivot(view, found, rows, items)
        frame.axis = list(dict.fromkeys(items))
        return frame, [kinds[items.index(item)] for item in frame.axis]
    read = [_read(found, name, rows) for name in view.y]
    if view.task == "trend" and all(periods) and not ordered:
        frame.axis, frame.ordered, frame.wide = periods, True, True
        frame.series = [
            Series(item, *([getattr(r, f)[at] for r in read] for f in FIELDS))
            for at, item in enumerate(items)
        ]
        for drawn, row_kind in zip(frame.series, kinds, strict=True):
            drawn.kind = row_kind
        return frame, ["data"] * len(periods)
    frame.series = read
    return frame, kinds


def _keep(frame: Frame, positions: list[int]) -> None:
    frame.axis = [frame.axis[at] for at in positions]
    for item in frame.series:
        for name in FIELDS:
            setattr(item, name, [getattr(item, name)[at] for at in positions])


def _references(frame: Frame, kinds: list[str]) -> None:
    """Total and subtotal rows are drawn as references, not peers, unless the focus names them."""
    asked = {name.casefold() for name in frame.focus}
    if frame.wide:
        frame.references = [
            s for s in frame.series if s.kind != "data" and s.name.casefold() not in asked
        ]
        frame.series = [s for s in frame.series if s not in frame.references]
        return
    peers = [at for at, k in enumerate(kinds) if k == "data" or frame.axis[at].casefold() in asked]
    for at in sorted(set(range(len(frame.axis))) - set(peers)):
        parts = [[getattr(s, f)[at] for s in frame.series] for f in FIELDS]
        frame.references.append(Series(frame.axis[at], *parts))
    _keep(frame, peers)


def _places(texts: list[str | None]) -> int:
    return max((len(t.split(".")[-1]) for t in texts if t and "." in t), default=0)


def _sums(parts: list[float], whole: float, places: int) -> bool:
    return abs(sum(parts) - whole) <= ROUNDING * len(parts) * 10**-places + 1e-9


def _whole(frame: Frame) -> None:
    """A breakdown's or share's whole: a total row, or the one item that equals the others' sum."""
    if len(frame.series) != 1:
        return
    lead = frame.series[0]
    if frame.references:
        frame.whole = frame.references.pop(0)
        return
    if (at := _summed(frame)) is not None:
        frame.whole = Series(frame.axis[at], [lead.values[at]], [lead.shown[at]], [lead.cells[at]])
        _keep(frame, [i for i in range(len(lead.values)) if i != at])


def _summed(frame: Frame) -> int | None:
    """The one item of a single series that equals the sum of the others, their total."""
    lead = frame.series[0]
    for at, value in enumerate(lead.values):
        others = [v for i, v in enumerate(lead.values) if i != at and v is not None]
        if value is not None and len(others) >= 2 and _sums(others, value, _places(lead.shown)):
            return at
    return None


def _sum_reference(frame: Frame) -> None:
    """A counted or summed item equal to the others' sum is their total, drawn as a reference."""
    if frame.wide or len(frame.series) != 1 or frame.kind not in ("count", "amount"):
        return
    at = _summed(frame)
    if at is not None and frame.axis[at].casefold() not in {f.casefold() for f in frame.focus}:
        lead = frame.series[0]
        frame.references.append(
            Series(frame.axis[at], [lead.values[at]], [lead.shown[at]], [lead.cells[at]])
        )
        _keep(frame, [i for i in range(len(frame.axis)) if i != at])


async def _options(view: View, found: dict, session: TableSession, item: str) -> str:
    """The rows the table holds for the one item left, so a breakdown or a focus can draw more."""
    stored = found["columns"][_at(found, view.x)]["stored"]
    if found["mode"] != "stored" or not stored:
        return f"Query more {view.x} values, with {item} as the focus."
    alias = found["tables"][0]
    card = session.offered[alias][1]
    quoted = item.replace("'", "''")
    hints = []
    for name in [c["name"] for c in card["columns"] if c["type"] in LABEL_TYPES]:
        sql = (
            f'SELECT "{name}", min(_row) FROM {alias} WHERE trim("{stored}") = \'{quoted}\' '
            f'AND "{name}" IS NOT NULL GROUP BY 1 ORDER BY 2'
        )
        found_rows = (await session.query(sql, {}, [], {}))["rows"]
        if name != stored and 2 <= len(found_rows) <= rules.MAX_ITEMS:
            listed = ", ".join(f"{label} (_row {row})" for label, row in found_rows)
            hints.append(f"its {name} rows {listed}, which a breakdown can draw")
    sql = f'SELECT count(DISTINCT "{stored}") FROM {alias}'
    peers = (await session.query(sql, {}, [], {}))["rows"][0][0]
    hints.append(f"or keep its {peers} {stored} values with {item} as the focus")
    return f"{card['title']} holds {'; '.join(hints)}."


def _check(frame: Frame) -> None:
    labels = [*frame.axis, *(s.name for s in [*frame.series, *frame.references])]
    for name in frame.focus:
        if name.casefold() not in {label.casefold() for label in labels}:
            close = difflib.get_close_matches(name, labels, n=3, cutoff=0.3) or labels[:5]
            raise FigureRefused(f"The focus {name} is not an item. Closest: {', '.join(close)}.")
    names = [s.name for s in frame.series] if frame.wide else frame.axis
    if twice := next((name for name in names if names.count(name) > 1), None):
        raise FigureRefused(
            f"Two items are labelled {twice}: add the column that tells them apart."
        )
    if frame.task != "table" and len(frame.series) > 5 and not frame.wide:
        raise FigureRefused("A chart draws at most five value columns: keep the ones asked about.")


async def _check_parts(view: View, found: dict, frame: Frame, session: TableSession) -> None:
    """A comparison, share or breakdown needs two items, and a share's parts must make its whole."""
    if view.task in ("share", "breakdown"):
        _whole(frame)
    if len(frame.axis) < 2:
        item = frame.axis[0] if frame.axis else view.x
        options = await _options(view, found, session, item)
        raise FigureRefused(f"The result leaves one item, {item}. {options}")
    if view.task != "share" or len(frame.series) != 1:
        return
    whole = frame.whole.values[0] if frame.whole else 100.0 if frame.kind == "percent" else None
    lead = frame.series[0]
    if whole and not _sums([v or 0 for v in lead.values], whole, _places(lead.shown)):
        raise FigureRefused("The parts do not add up to their whole: draw a comparison instead.")
    if len(frame.axis) > rules.MAX_PARTS:
        raise FigureRefused(
            f"A share draws up to {rules.MAX_PARTS} parts: group the rest as Other."
        )


def _period_gaps(view: View, found: dict, session: TableSession) -> None:
    """A trend over period columns draws every period the table holds between its first and last."""
    card = session.offered[found["tables"][0]][1] if found["mode"] == "stored" else None
    drawn = [c["stored"] for c in found["columns"] if c["name"] in view.y]
    stored = [c["name"] for c in card["columns"] if c["period"]] if card else []
    if not drawn or not set(drawn) <= set(stored):
        return
    span = stored[stored.index(drawn[0]) : stored.index(drawn[-1]) + 1]
    if missing := [name for name in span if name not in drawn]:
        raise FigureRefused(f"The trend skips the period columns {', '.join(missing)}: add them.")


def _limit(frame: Frame, chart: bool) -> str:
    """Keeps a long chart's ten leading items, or a long table's first rows, and says so."""
    count = len(frame.series) if frame.wide else len(frame.axis)
    if chart and count > rules.MAX_ITEMS and frame.wide:
        frame.series = sorted(frame.series, key=lambda s: -(s.values[-1] or 0))[: rules.KEPT]
    elif chart and count > rules.MAX_ITEMS:
        _keep(frame, sorted(rules.by_value(frame)[: rules.KEPT]))
    elif not chart and count > rules.MAX_TABLE_ROWS:
        _keep(frame, list(range(rules.MAX_TABLE_ROWS)))
    else:
        return ""
    return f"{rules.KEPT if chart else rules.MAX_TABLE_ROWS} of {count}"


def _gap(a: float, b: float, kind: str, places: int) -> str:
    """A difference between two values as they are displayed, so it matches their labels."""
    gap = round(round(a, places) - round(b, places), places)
    return f"{gap:+,.{places}f}" + (" percentage points" if kind == "percent" else "")


def _trend_facts(frame: Frame, places: int) -> dict:
    found = {}
    for s in frame.series:
        points = [p for p in zip(frame.axis, s.values, s.shown, strict=True) if p[1] is not None]
        if len(points) >= 2:
            found[s.name] = {
                "first": f"{points[0][2]} in {points[0][0]}",
                "last": f"{points[-1][2]} in {points[-1][0]}",
                "change": _gap(points[-1][1], points[0][1], frame.kind, places),
                "highest": max(points, key=lambda p: p[1])[0],
                "lowest": min(points, key=lambda p: p[1])[0],
                "last_change": _gap(points[-1][1], points[-2][1], frame.kind, places),
            }
    return {"series": found}


def facts(frame: Frame) -> dict:
    """The numbers the prose may state, computed at the displayed precision."""
    places = _places([t for s in frame.series for t in s.shown])
    if not frame.series:
        return {}
    if len(frame.axis) > 1 and (frame.task == "trend" or frame.wide):
        return _trend_facts(frame, places)
    lead = frame.series[-1]
    items = [i for i in zip(frame.axis, lead.values, lead.shown, strict=True) if i[1] is not None]
    if not items:
        return {}
    ranks = sorted(items, key=lambda i: -i[1])
    found: dict = {"values": {label: text for label, _, text in ranks}}
    found |= {"largest": ranks[0][0], "smallest": ranks[-1][0]}
    if len(frame.series) > 1:
        found["by_series"] = {
            s.name: dict(zip(frame.axis, s.shown, strict=True)) for s in frame.series
        }
    whole = frame.whole.values[0] if frame.whole else None
    if frame.whole:
        found["whole"] = f"{frame.whole.name} {frame.whole.shown[0]}"
    if frame.task == "share" and frame.kind == "percent" and not frame.whole:
        whole = 100.0
    if whole and frame.task in ("share", "breakdown"):
        found["share_of_whole"] = {label: f"{v / whole * 100:.1f}%" for label, v, _ in items}
    wanted = {name.casefold() for name in frame.focus}
    subject = next((i for i in ranks if i[0].casefold() in wanted), ranks[0])
    if subject[0].casefold() in wanted:
        found["focus"] = {"item": subject[0], "rank": f"{ranks.index(subject) + 1} of {len(ranks)}"}
    found["compared_with"] = {
        label: _gap(subject[1], value, frame.kind, places)
        + (
            f", {round(subject[1], places) / round(value, places):.1f} times"
            if round(value, places)
            else ""
        )
        for label, value, _ in ranks
        if label != subject[0]
    }
    return found


def _constant(found: dict, rows: list[list], skip: set) -> str:
    """The innermost label every drawn row shares, such as the measure a filter kept."""
    for column in reversed(found["columns"]):
        if column["role"] != "label" or column["name"] in skip:
            continue
        values = {str(row[_at(found, column["name"])] or "").strip() for row in rows}
        if len(values) == 1 and (value := values.pop()):
            return value
    return ""


async def _shared(found: dict, rows: list[list], skip: set, session: TableSession) -> str:
    """The innermost label every drawn row shares in its table, selected by the query or not."""
    at = next((i for i, c in enumerate(found["columns"]) if c["role"] == "row"), None)
    if found["mode"] != "stored" or at is None:
        return _constant(found, rows, skip)
    alias, numbers = found["tables"][0], sorted({row[at] for row in rows})
    stored = {c["stored"] for c in found["columns"] if c["name"] in skip}
    full = await session.query(
        f"SELECT * FROM {alias} WHERE _row IN ({', '.join(map(str, numbers))})", {}, [], {}
    )
    return _constant(full, full["rows"], stored)


def _caption(view: View, found: dict, frame: Frame, shared: str, note: str) -> dict:
    """The caption's parts: what is measured, its unit, scope, source and any caveat."""
    columns = {c["name"]: c for c in found["columns"]}
    first = columns[view.y[0]]
    # A label that names its period tells columns apart, not what they measure.
    dated = first["period"] and first["period"] in first["label"]
    single = len(view.y) == 1 and first["type"] != "mixed" and not dated
    measure = (first["label"] if single else "") or view.measure
    measure = measure or shared
    by_period = frame.wide or columns[view.x]["type"] == "period"
    periods = [p for p in (frame.axis if by_period else [s.period for s in frame.series]) if p]
    scope = f"{periods[0]} to {periods[-1]}" if len(set(periods)) > 1 else "".join(periods[:1])
    return {
        "measure": measure or found.get("worksheet") or found.get("title") or "Value",
        "unit": rules.unit_text(frame.kind, frame.unit),
        "scope": scope,
        "source": found["source"],
        "locator": found.get("worksheet") or (f"p. {found['page']}" if found.get("page") else ""),
        "note": note,
    }


async def _bind(view: View, session: TableSession, results: dict, sources: list[dict]) -> dict:
    try:
        found = await session.query(view.sql, results, sources, view.types)
    except QueryError as error:
        tables = "; ".join(
            f"{alias}: {', '.join(c['name'] for c in card['columns'])}"
            for alias, (_, card) in session.offered.items()
        )
        raise FigureRefused(f"The query fails: {error}. Tables: {tables}.") from None
    names = [c["name"] for c in found["columns"]]
    if missing := [name for name in [view.x, *view.y, view.series] if name and name not in names]:
        raise FigureRefused(f"{', '.join(missing)} not in the result, whose columns are {names}.")
    return found


def _tile(frame: Frame, caption: dict) -> dict:
    """A stat tile: one value, labelled, with its change against the period before when drawn."""
    lead = frame.series[-1]
    tile = {"label": caption["measure"], "item": frame.axis[0], "value": lead.shown[0]}
    if (
        len(frame.series) == 2
        and frame.series[0].period
        and None not in (lead.values[0], frame.series[0].values[0])
    ):
        places = _places([lead.shown[0], frame.series[0].shown[0]])
        change = _gap(lead.values[0], frame.series[0].values[0], frame.kind, places)
        tile |= {"change": change, "against": frame.series[0].period}
    return tile


async def _view(
    view: View, session: TableSession, results: dict, sources: list, colors: dict, overview: bool
) -> dict:
    found = await _bind(view, session, results, sources)
    rows = [row for row in found["rows"] if not _meta(found, row).get("hidden")]
    if not rows:
        raise FigureRefused("The query returns no rows the workbook shows.")
    frame, kinds = _frame(view, found, rows)
    _references(frame, kinds)
    if view.task == "compare":
        _sum_reference(frame)
    _check(frame)
    # An overview shows one value as a stat tile, where a single view would answer it in prose.
    tile = overview and len(frame.axis) == 1 and not frame.wide
    if view.task in ("compare", "share", "breakdown") and not tile:
        await _check_parts(view, found, frame, session)
    if frame.wide:
        _period_gaps(view, found, session)
    shared = await _shared(found, rows, {view.x, view.series}, session)
    caption = _caption(
        view, found, frame, shared, _limit(frame, "table" not in (view.task, view.form))
    )
    by = found["columns"][_at(found, view.series or view.x)]["label"] or view.x
    scope = f", {caption['scope']}" if caption["scope"] else ""
    spec = rules.design(
        frame, caption, view.title or f"{caption['measure']} by {by.lower()}{scope}", colors
    )
    if tile:
        spec |= {"form": "tile", "tile": _tile(frame, caption), "height": 0}
    offered = {alias: session.offered[alias] for alias in found["tables"]}
    state = {
        "question": view.question,
        "task": view.task,
        "sql": view.sql,
        "tables": [
            {
                "alias": a,
                "document_id": str(d["_id"]),
                "table": c["table"],
                "filename": d["filename"],
                "columns": [column["name"] for column in c["columns"]],
            }
            for a, (d, c) in offered.items()
        ],
        **view.model_dump(include={"x", "y", "series", "focus"}),
        "form": spec["form"],
        "items": ([s.name for s in frame.series] if frame.wide else frame.axis)[:STATE_ITEMS],
        "colors": {s["name"]: at for at, s in enumerate(spec["series"])},
    }
    return {
        "title": view.title,
        "spec": spec,
        "facts": facts(frame),
        "found": found,
        "state": state,
    }


async def visualize(
    args: dict, session: TableSession, results: dict, sources: list[dict], colors: dict
) -> tuple[str, dict]:
    """The reply to the model and the activity content, or FigureRefused with its reason."""
    try:
        call = Visualize.model_validate(args)
    except ValidationError as error:
        first = error.errors()[0]
        raise FigureRefused(f"Invalid call at {first['loc']}: {first['msg']}") from None
    overview = len(call.views) > 1
    views = [await _view(view, session, results, sources, colors, overview) for view in call.views]
    numbers = sorted({n for v in views for n in v["found"]["sources"] if n})
    titles = [v["title"] or v["spec"]["title"] for v in views]
    content = {
        "kind": "visual",
        "status": "ready",
        "title": titles[0] if len(views) == 1 else "Overview: " + "; ".join(titles),
        "views": [{key: v[key] for key in ("title", "spec", "facts")} for v in views],
        "sources": numbers,
        "documents": {str(n): sources[n - 1]["filename"] for n in numbers if n <= len(sources)},
        "state": {**views[0]["state"], "views": [v["state"] for v in views[1:]]},
    }
    if len(json.dumps(content, ensure_ascii=False, default=str)) > MAX_VISUAL_BYTES:
        raise FigureRefused("The visual exceeds its size limit: draw fewer rows.")
    drawn = "; ".join(
        f"{v['spec']['form']}: {v['spec']['title']} [{v['found']['source']}]" for v in views
    )
    facts_out = [v["facts"] for v in views] if len(views) > 1 else views[0]["facts"]
    return json.dumps({"drawn": drawn, "facts": facts_out}, ensure_ascii=False), content


def activity(activity_id: str, content: dict) -> dict:
    return {"id": activity_id, "role": "activity", "activityType": VISUAL_TYPE, "content": content}


def _readings(token: str) -> set[float]:
    found = set()
    for text in (token.replace(",", ""), token.replace(".", "").replace(",", ".")):
        try:
            found.add(float(text))
        except ValueError:
            continue
    return found


def untraceable(
    prose: str, question: str, content: dict, results: dict, sources: list
) -> list[str]:
    """Prose numbers found in neither the results, the facts, the question nor a cited passage."""
    texts = [question, json.dumps(content.get("views", []), ensure_ascii=False)]
    texts += [s.get("text", "") for s in sources]
    texts += [json.dumps(r.get("rows", []), default=str) for r in results.values()]
    known = {
        value for text in texts for token in NUMBER.findall(text) for value in _readings(token)
    }
    found = []
    for token in (t.rstrip(".,") for t in NUMBER.findall(re.sub(r"\[\d+\]", "", prose))):
        digits = len(re.split(r"[.,]", token)[-1]) if re.search(r"[.,]\d+$", token) else 0
        if not any(abs(round(k, digits) - v) < 1e-9 for v in _readings(token) for k in known):
            found.append(token)
    return found
