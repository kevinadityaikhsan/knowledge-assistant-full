"""A visual answer's A2UI surface: its data filled from the answer's queries, and its checks."""

import re
from collections import Counter
from collections.abc import Iterator
from itertools import combinations

import jsonschema

from knowledge_assistant.visualizations import bindings, datasets, sizing

A2UI_VERSION = "1.0"
ACTIVITY_TYPE = "generative-ui-surface"
CHAT_TARGET = "chat"
ROOT = "root"
OPERATIONS = ("createSurface", "updateComponents", "updateDataModel")
# The share of the largest value that bars from zero must span for their lengths to differ visibly.
VISIBLE_SPREAD = 0.05
# Categories a bar chart holds, beyond which its bars run past a few screens of a phone.
MAX_BARS = 50
# Parts a pie or donut shows at most, beyond which slices can't be told apart.
MAX_SLICES = 6
# Props that size or place a component, whose numbers state nothing about the data.
GEOMETRY = {"viewBox", "d", "width", "height", "size", "preserveAspectRatio", "gap", "padding"}
# The colours an Svg resolves: CopilotKit's text tokens, and none or currentColor.
PAINTS = (
    "default",
    "prose",
    "primary",
    "emphasis",
    "secondary",
    "tertiary",
    "success",
    "info",
    "warning",
    "caution",
    "danger",
    "discovery",
    "none",
    "currentColor",
)
CSS_COLOUR = re.compile(r"#[0-9a-fA-F]{3,8}|(rgb|rgba|hsl|hsla|var)\(")
# A drawn character's width as a share of its font size, the widest the app's font gives a label.
CHARACTER_WIDTH = 0.5
ENVELOPE = {"id", "component", "accessibility", "catalogId", "metadata"}
# Props that name a component, a column or an example input, so their digits claim no number.
NAMING = {"children", "child", "componentId", "cellComponents", "xKey", "key", "placeholder"}
# Components a Table row's cell may not hold, as the Table already draws each cell.
TABLE_PARTS = {"TableSection", "TableRow", "TableCell"}
# Inputs whose bound value the reader sets, so the number they start from is no claim.
INPUTS = {"TextField", "Slider", "Select", "SegmentedControl", "RadioGroup"}
# A dash after a word or a period's last digit is a range, and a clock time is one number.
NUMBER = re.compile(r"(?:(?<!\w)(?<!\d\s)-)?\d[\d,]*(?:\.\d+|:\d\d(?!\d))?")
# Small numbers a source may spell out, in English and Indonesian, which a visual writes as digits.
ENGLISH = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen"
TEENS = "fifteen sixteen seventeen eighteen nineteen twenty"
INDONESIAN = "nol satu dua tiga empat lima enam tujuh delapan sembilan sepuluh sebelas"
NUMBER_WORDS = {
    word: str(value)
    for words in (f"{ENGLISH} {TEENS}", INDONESIAN)
    for value, word in enumerate(words.split())
}
WORD = re.compile(r"\b(" + "|".join(NUMBER_WORDS) + r")\b", re.IGNORECASE)


class SurfaceRefused(ValueError):
    """A surface the checks refuse, with every reason the visual agent can correct."""


def numbers_in(text: str) -> set[str]:
    """The numbers a text writes, without grouping, as a surface's literals are compared by."""
    return {found.replace(",", "").replace(":", ".") for found in NUMBER.findall(text)}


def _dynamic(value: object) -> bool:
    return isinstance(value, dict) and ("@path" in value or "@call" in value)


def components(operations: list[dict]) -> list[dict]:
    """The components a surface ends with, as a later operation replaces a component by its id."""
    found: dict = {}
    for operation in operations:
        for key in ("createSurface", "updateComponents"):
            found |= {
                node.get("id"): node for node in (operation.get(key) or {}).get("components") or []
            }
    return list(found.values())


def _shaped(operations: object) -> bool:
    """Operations, their components and data model as objects, which every later check reads."""
    if not isinstance(operations, list) or not all(isinstance(o, dict) for o in operations):
        return False
    bodies = [o[key] for o in operations for key in OPERATIONS if key in o]
    if not all(isinstance(body, dict) for body in bodies):
        return False
    groups = [body.get("components", []) for body in bodies]
    if not all(isinstance(group, list) for group in groups):
        return False
    models = [body["dataModel"] for body in bodies if "dataModel" in body]
    return all(_component(node) for group in groups for node in group) and all(
        isinstance(model, dict) for model in models
    )


def _component(node: object) -> bool:
    """A component object with the id and the name every check reads."""
    return isinstance(node, dict) and all(isinstance(node.get(k), str) for k in ("id", "component"))


def opened(operations: list[dict]) -> dict:
    """The createSurface body, or SurfaceRefused when the operations can't be read."""
    if not _shaped(operations):
        raise SurfaceRefused(
            "Write every operation, its components and dataModel as JSON objects, each component "
            "with an id and a component name."
        )
    if not operations or "createSurface" not in operations[0]:
        raise SurfaceRefused("Start with one createSurface operation.")
    return operations[0]["createSurface"]


def _components(operations: list[dict]) -> tuple[str, list[dict], dict, list[str]]:
    """The surface's id, its components, the data model it starts with and structural faults."""
    faults: list[str] = []
    create = opened(operations)
    surface_id = create.get("surfaceId")
    model = dict(create.get("dataModel") or {})
    for operation in operations:
        if operation.get("version") != A2UI_VERSION:
            faults.append('Give every operation "version":"1.0".')
    for operation in operations[1:]:
        if "updateComponents" in operation:
            update = operation["updateComponents"]
        elif "updateDataModel" in operation:
            update = operation["updateDataModel"]
            if update.get("path", "").count("/") == 1:
                model[update["path"][1:]] = update.get("value")
        else:
            faults.append("Use only createSurface, updateComponents and updateDataModel.")
            continue
        if update.get("surfaceId") != surface_id:
            faults.append("Every operation must name the surface the createSurface opened.")
    return surface_id, components(operations), model, faults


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
        # A value bound at any depth is the client's to fill, so its schema error is no fault.
        errors = [
            error
            for error in jsonschema.validators.validator_for(prop)(prop).iter_errors(value)
            if not any(_dynamic(inner) for inner in bindings.values(error.instance))
        ]
        if errors:
            faults.append(
                f"{node['component']} {key}: {jsonschema.exceptions.best_match(errors).message}"
            )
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
        paths = ", ".join(f"/{name}" for name in queries) or "none"
        return [f"Bind a Chart's data to one query, by one of these paths: {paths}."]
    query = queries[key]
    names = {column["name"] for column in query["columns"]}
    series = sizing.series_keys(node)
    faults = [
        f"The query {key} has no column {name}."
        for name in [node.get("xKey"), *series]
        if name and name not in names
    ]
    values = [column["name"] for column in query["columns"] if column["role"] == "value"]
    faults += [
        f"{name} holds text, which a chart cannot measure: chart one of {', '.join(values)}."
        for name in series
        if name in names and name not in values
    ]
    turns = (f"{key}_by_", *(f"{key}_{name}_by_" for name in series))
    faults += _repeated_labels(node, query, [k for k in queries if k.startswith(turns)])
    if len(query["rows"]) < 2:
        faults.append(
            "A chart of one row compares nothing: write its figure beside its label, or query "
            "the rows it compares."
        )
    form = node.get("chartType", "bar")
    if form == "bar" and len(query["rows"]) > MAX_BARS:
        faults.append(
            f"{len(query['rows'])} rows make too many bars to read: draw a line over periods, or a "
            "scatter, with a value column as its xKey where the query has two."
        )
    if form in ("bar", "area"):
        # The app's chart puts zero on a bar or area axis whose minimum is unset.
        low = (node.get("yAxis") or {}).get("min")
        if low is not None and low > 0:
            faults.append(
                f"A {form} chart's length is its value: set yAxis.min to 0 or leave it unset, or "
                "show values that differ little as a line or scatter with a fitted axis."
            )
        spreads = [query["profile"][s]["spread"] for s in series if s in query["profile"]]
        # Equal values look alike because they are, so only a small difference is refused.
        if spreads and 0 < max(spreads) < VISIBLE_SPREAD:
            faults.append(
                f"From zero, these {form}s would look alike: draw a line or scatter with a fitted "
                "yAxis, or chart each value's difference from a reference."
            )
    faults += _unit_faults(node, series, query["profile"]) + _range_faults(node, query, series)
    if node.get("stacked") and (total := _total_series(query["rows"], series)):
        faults.append(f"{total} is the sum of the other series: stacking it counts them twice.")
    return faults + _part_faults(node, query)


def _range_faults(node: dict, query: dict, series: list[str]) -> list[str]:
    """A value axis that holds every plotted value, as a range set too narrow cuts some off."""
    axis = node.get("yAxis") or {}
    low, high = axis.get("min"), axis.get("max")
    values = sizing.plotted(query, series, bool(node.get("stacked")))
    if node.get("chartType") in ("pie", "donut") or not values:
        return []
    cut = [v for v in values if (low is not None and v < low) or (high is not None and v > high)]
    if not cut:
        return []
    fault = (
        f"yAxis from {low} to {high} cuts off values, which run from {min(values):g} to "
        f"{max(values):g}: leave min and max unset to fit them, or set a range that holds them."
    )
    return [fault]


def _part_faults(node: dict, query: dict) -> list[str]:
    """A pie or donut of few parts, named by a legend as its slices carry no labels."""
    form = node.get("chartType", "bar")
    if form not in ("pie", "donut"):
        return []
    faults = [f"A {form} shows up to {MAX_SLICES} parts: use a bar chart."]
    faults = faults if len(query["rows"]) > MAX_SLICES else []
    if node.get("showLegend") is False:
        faults.append(f"Leave showLegend unset, as a {form} names its parts only in the legend.")
    return faults


def _repeated_labels(node: dict, query: dict, views: list[str]) -> list[str]:
    """Categories named once each, as a repeated label would draw two measures as one."""
    label = node.get("xKey")
    if node.get("chartType") == "scatter" or label not in {c["name"] for c in query["columns"]}:
        return []
    names = [row[label] for row in query["rows"]]
    if unnamed := sum(1 for name in names if name in (None, "")):
        fault = f"{unnamed} rows of {query['key']} have no {label}, so a chart cannot name them"
        return [f"{fault}: show the rows in a table."]
    repeated = [name for name, n in Counter(names).items() if n > 1]
    if not repeated:
        return []
    shown = ", ".join(map(str, repeated[:3]))
    other = f"its view /{views[0]}" if views else "a scatter of two value columns, or a table"
    fault = f"The rows of {query['key']} repeat {shown}: chart a query that names each {label} once"
    return [f"{fault}, or {other}."]


def _percent(queries: dict[str, dict], table: str, row: str, column: str) -> bool:
    """Whether a bound cell holds a percentage, by its column's kind or its mixed row's unit."""
    query = queries.get(table.removesuffix("_table")) or {}
    kind = (query.get("profile", {}).get(column) or {}).get("kind")
    units = query.get("units") or []
    at = int(row) if row.isdigit() else len(units)
    return kind == "percent" or (kind == "mixed" and at < len(units) and units[at] == "percent")


def _figure_faults(nodes: list[dict], queries: dict[str, dict]) -> list[str]:
    """Bound percentages shown with their sign, as a table cell holds the number alone."""
    cells = [
        path[1:].split("/")
        for node in nodes
        for path in bindings.paths(node)
        if path.startswith("/") and path.count("/") == 3
    ]
    percents = [column for table, row, column in cells if _percent(queries, table, row, column)]
    written = any("%" in v for node in nodes for v in bindings.values(node) if isinstance(v, str))
    if not percents or written:
        return []
    return [f"Write % beside the figure from {percents[0]}, in its label or next to it."]


def _unit_faults(node: dict, series: list[str], profile: dict) -> list[str]:
    """A chart's series of one unit each and together, on the scale its format reads."""
    faults = []
    for name in series:
        units = (profile.get(name) or {}).get("units") or []
        if len(units) > 1:
            faults.append(
                f"{name} holds {' and '.join(units)} rows: chart rows of one unit, from a path "
                f"with _{' or _'.join(units)} after the query's key."
            )
    kinds = [profile.get(name) or {} for name in series]
    measures = {sizing.unit_of(kind) for kind in kinds} - {None}
    if len(measures) > 1:
        faults.append(
            f"These series hold {' and '.join(sorted(' '.join(m).strip() for m in measures))} "
            "values: chart series of one unit, and show the others in their own chart or a table."
        )
    counts = [k for k in kinds if k.get("kind") == "count" and k.get("largest", 0) >= 1000]
    if counts and node.get("format") != "number":
        faults.append(
            'Counts of 1,000 or more are shown with thousands grouped: set "format":"number".'
        )
    if node.get("showValueLabels") and any(k.get("largest", 0) >= 10_000 for k in counts):
        faults.append(
            "Value labels shorten counts of 10,000 or more, such as 17K: leave showValueLabels "
            "unset, as the axis and tooltips carry them."
        )
    if node.get("format") == "percent" and any(
        k.get("kind") == "percent" or "percent" in k.get("units", []) for k in kinds
    ):
        faults.append(
            "These percentages are already on a 0 to 100 scale, and format percent reads values "
            "as fractions: leave format unset and put % in the axis label."
        )
    return faults


def _extents(node: dict) -> Iterator[tuple[str, float, float, float, float]]:
    """Each shape and text of a drawing as its name and the box it covers."""
    for rect in node.get("rects") or []:
        x, y = rect["x"], rect["y"]
        yield f"the rect at {x},{y}", x, y, x + rect["width"], y + rect["height"]
    for circle in node.get("circles") or []:
        x, y, r = circle["cx"], circle["cy"], circle["r"]
        yield "a circle", x - r, y - r, x + r, y + r
    for line in node.get("lines") or []:
        xs, ys = (line["x1"], line["x2"]), (line["y1"], line["y2"])
        yield "a line", min(xs), min(ys), max(xs), max(ys)
    for text in node.get("texts") or []:
        size = text.get("size") or 16
        wide = len(text["text"]) * size * CHARACTER_WIDTH
        start = {"middle": text["x"] - wide / 2, "end": text["x"] - wide}
        left = start.get(text.get("anchor") or "start", text["x"])
        yield f"the text '{text['text']}'", left, text["y"] - size, left + wide, text["y"]


def _collision_faults(node: dict) -> list[str]:
    """Boxes kept apart and labels kept apart, as overlapping ones cannot be read."""
    found = list(_extents(node))
    boxes = [box for box in found if box[0].startswith(("the rect", "a circle"))]
    texts = [box for box in found if box[0].startswith("the text")]
    pairs = [(a, b) for group in (boxes, texts) for a, b in combinations(group, 2)]
    clashes = [f"Keep {a[0]} and {b[0]} apart." for a, b in pairs if _overlapping(a, b)]
    return list(dict.fromkeys(clashes))[:4]


def _overlapping(a: tuple, b: tuple) -> bool:
    """Two boxes sharing more than a pixel each way, as an edge they share is no overlap."""
    wide = min(a[3], b[3]) - max(a[1], b[1])
    high = min(a[4], b[4]) - max(a[2], b[2])
    return wide > 1 and high > 1


def _drawing_faults(node: dict) -> list[str]:
    """A drawing whose every shape and text lies inside its viewBox, so none is cut off."""
    box = [float(n) for n in str(node.get("viewBox") or "").replace(",", " ").split()]
    if len(box) != 4:
        return ['Give an Svg a "viewBox":"0 0 <width> <height>".']
    x0, y0, x1, y1 = box[0], box[1], box[0] + box[2], box[1] + box[3]
    outside = [
        name
        for name, left, top, right, bottom in _extents(node)
        if left < x0 or top < y0 or right > x1 or bottom > y1
    ]
    return [f"Keep {name} inside the viewBox." for name in dict.fromkeys(outside)][:6]


def _paint_faults(node: dict) -> list[str]:
    """A drawing's colours as CopilotKit resolves them, with boxes left open for their labels."""
    shapes = [*(node.get("rects") or []), *(node.get("circles") or [])]
    faults = ['Draw each rect and circle with "fill":"none", as a filled box hides its label.']
    faults = faults if any(shape.get("fill") != "none" for shape in shapes) else []
    lines = [item for key in ("texts", "lines", "paths") for item in node.get(key) or []]
    keys = ("fill", "stroke", "color")
    colours = {p[k] for p in [node, *shapes, *lines] for k in keys if isinstance(p.get(k), str)}
    unknown = sorted(c for c in colours if c not in PAINTS and not CSS_COLOUR.match(c))
    if unknown:
        faults.append(f"{', '.join(unknown)} is not a colour: use one of {', '.join(PAINTS)}.")
    return faults


def _total_series(rows: list[dict], series: list[str]) -> str | None:
    """A stacked series whose every value is the sum of the others, within their rounding."""
    for total in series:
        parts = [s for s in series if s != total]
        sums = [[row.get(name, "") for name in [total, *parts]] for row in rows]
        if parts and sums and all(all(datasets.is_number(v) for v in values) for values in sums):
            # Each rounded part may be off by half its last digit.
            slack = [sum(0.5 * 10 ** -len(v.partition(".")[2]) for v in values) for values in sums]
            gaps = [abs(float(v[0]) - sum(map(float, v[1:]))) for v in sums]
            if all(gap <= room + 1e-9 for gap, room in zip(gaps, slack, strict=True)):
                return total
    return None


def _claims(node: object, formula: bool = False, names: frozenset = frozenset()) -> Iterator[str]:
    """The numbers a value states: those in its text and a formula's constants, not its sizes."""
    if isinstance(node, str) and not node.startswith("/"):
        yield from numbers_in(bindings.TEMPLATE.sub("", node))
    elif isinstance(node, int | float) and not isinstance(node, bool) and formula:
        yield f"{node:g}"
    elif isinstance(node, dict):
        inside = formula or "@call" in node
        for key, value in node.items():
            if key not in ("@path", "@call", *names) and key not in GEOMETRY:
                yield from _claims(value, inside, names)
    elif isinstance(node, list):
        for value in node:
            yield from _claims(value, formula, names)


def _number_faults(nodes: list[dict], model: dict, allowed: set[str]) -> list[str]:
    """Numbers the surface states itself, which must come from the answer's evidence."""
    bound = {
        node["value"]["@path"][1:]
        for node in nodes
        if node["component"] in INPUTS and bindings.bound(node.get("value"))
    }
    written = {
        n
        for node in nodes
        for key, value in node.items()
        if key not in ENVELOPE | GEOMETRY | NAMING
        for n in _claims(value, names=frozenset(NAMING))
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
    for node in nodes:
        entry = entries.get(node.get("component"))
        if entry is None:
            faults.append(f"{node.get('component')} is not in the catalog.")
            continue
        schema = _catalog_faults(node, entry)
        faults += schema
        # Props of the wrong shape are reported once, before the checks that read them.
        if schema:
            continue
        missing = [ref for ref in _references(node, entry) if ref not in ids]
        faults += [f"{node['id']} names a missing component {ref}." for ref in missing]
        if node["component"] == "Chart":
            faults += _chart_faults(node, queries)
        if node["component"] == "Svg":
            faults += _drawing_faults(node) + _paint_faults(node) + _collision_faults(node)
        if node["component"] == "Table":
            faults += _cell_faults(node, nodes)
    return faults + _title_faults(nodes) + _figure_faults(nodes, queries)


def _cell_faults(table: dict, nodes: list[dict]) -> list[str]:
    """A Table's cells as text, numbers or inline components, as the Table draws each cell."""
    kinds = {node.get("id"): node.get("component") for node in nodes}
    named = [*(table.get("cellComponents") or [])]
    named += [
        cell["componentId"]
        for row in table.get("rows") or []
        if isinstance(row, list)
        for cell in row
        if isinstance(cell, dict) and "componentId" in cell
    ]
    parts = sorted({ref for ref in named if kinds.get(ref) in TABLE_PARTS})
    if not parts:
        return []
    return [
        (
            f"A Table's rows hold text, numbers or inline components, never {', '.join(parts)}: "
            "write the cell's text in the row, or build the table from TableRow children."
        )
    ]


def _title_faults(nodes: list[dict]) -> list[str]:
    """Several charts each named, as their bars alone don't tell them apart."""
    charts = [node for node in nodes if node.get("component") == "Chart"]
    untitled = [chart["id"] for chart in charts if len(charts) > 1 and not chart.get("title")]
    if not untitled:
        return []
    return [f"Give each of several charts a title naming its measure: {', '.join(untitled)}."]


def checked(
    operations: list[dict], catalog: dict, queries: dict[str, dict], allowed: set[str]
) -> list[dict]:
    """The operations with the queries' data filled in, or SurfaceRefused with every fault."""
    _, nodes, model, faults = _components(operations)
    faults += _node_faults(nodes, catalog, queries)
    roots = bindings.roots(nodes)
    used = {root.removesuffix("_table") for root in roots} & set(queries)
    own = {k: v for k, v in model.items() if k.removesuffix("_table") not in queries}
    unset = sorted(r for r in roots if r.removesuffix("_table") not in queries and r not in own)
    faults += [f"/{root} is bound but neither a query nor set in dataModel." for root in unset]
    faults += _number_faults(nodes, own, allowed)
    filled = {key: datasets.chart_rows(queries[key]) for key in used}
    filled |= {f"{key}_table": queries[key]["table"] for key in used}
    entries = catalog.get("components") or {}

    def children(node: dict) -> list[str]:
        return _references(node, entries.get(node["component"]) or {})

    # A slot of the wrong shape is a fault already, which a search below it cannot read.
    if not faults and (blank := bindings.blank(nodes, filled, children)):
        faults.append(
            f"{', '.join(blank[:6])} holds no value, so a reader would see nothing there: bind a "
            "row and column that the query's table_path holds."
        )
    if faults:
        raise SurfaceRefused(" ".join(dict.fromkeys(faults)))
    operations = sizing.sized(operations, nodes, queries, children)
    create = {**operations[0]["createSurface"], "dataModel": {**own, **filled}}
    return [{**operations[0], "createSurface": create}, *operations[1:]]


def unfilled(operations: list[dict]) -> list[dict]:
    """The operations as the visual agent wrote them, without the rows `checked` filled in."""
    create = operations[0]["createSurface"]
    own = {k: v for k, v in (create.get("dataModel") or {}).items() if not isinstance(v, list)}
    return [{**operations[0], "createSurface": {**create, "dataModel": own}}, *operations[1:]]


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
        found |= {NUMBER_WORDS[word.lower()] for word in WORD.findall(text)}
    return found
