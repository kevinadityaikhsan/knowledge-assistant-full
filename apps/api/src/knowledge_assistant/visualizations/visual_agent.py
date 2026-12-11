"""The visual agent: one A2UI surface for an answer's point, written from CopilotKit's guide."""

import asyncio
import json
import logging
from dataclasses import dataclass
from uuid import uuid4

from ag_ui.core import RunAgentInput
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from knowledge_assistant.clients.llm import chat_model, error_kind
from knowledge_assistant.visualizations import datasets, flowchart, surfaces
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

logger = logging.getLogger(__name__)

RENDER_TOOL = "render_ui"
FLOWCHART_TOOL = "draw_flowchart"
# CopilotKit names its guide's context entry so, and the guide lists the catalog's components.
GUIDE = "Generative UI guide"
MAX_GUIDE_CHARS = 80_000
# A refused surface gets one corrected call before the answer goes on without it.
ATTEMPTS = 2
# A surface is written within 85 seconds, while a stalled call answers nothing in any time.
CALL_SECONDS = 90

SYSTEM = """You draw the one visual that supports an answer at work, as a generative UI surface.
Call render_ui once, with target "chat", using only the components and functions in the guide,
or draw_flowchart for a decision.
The answer's text states the point, cites the sources and gives the key figure; the visual makes
that same point the most visible thing, with a short title, no decoration and no prose,
citations or sources inside it. Write labels in the answer's language and numbers in English
notation.

Data:
- A chart binds one query by the path the brief lists for it, never a name of its own:
  "data":{"@path":"<path>"}, with xKey and series from its columns.
  Rows of unordered categories come ranked largest first, or as the query sorts them by a value.
  A key ending in _periods holds another query's rows by period, and one ending in _by_<column>
  holds one measure with a column per value of that column. Rows that mix units also come apart
  by unit, such as _percent and _count.
- A table, or one figure, reads a query's table_path, whose rows hold grouped text by column
  name. A table gives "columns" the labels the point needs and
  "children":{"componentId":"<row id>","path":"<table_path>"}, with one TableCell per column whose
  "text" is {"@path":"<column name>"}; a column of numbers is {"label":"<label>","align":"end"},
  with "align":"end" on its cells too. Leave out columns that repeat one value on every row. One
  figure binds one cell: {"@path":"<table_path>/<row index from 0>/<column name>"}, beside a
  label that names its unit, as the cell holds the number alone.
- Never copy a value you can bind: the server fills each query's path and table_path into the
  data model. Only a calculator sets "dataModel", with each of its inputs starting as "". A
  number you write must appear in the queries, the passages or the question; a number a passage
  spells out may be written in digits.
- Leave pixel sizes such as height and yAxis.width unset, as the components fit them.

Form, from the point and each value column's profile (smallest, largest, spread as a share of
the largest):
- One or two figures: a Row or List of label and value pairs. Steps or rules without branches,
  or passages compared: a List or a table of text. A List item's "value" is a short figure shown
  beside its label; a sentence goes in its "description".
- A table of numbers only when the point is to look values up, such as a listing asked for as a
  table. A point that compares, ranks or follows values is a chart of the columns that carry it,
  even when the query holds more, which the answer's text gives.
- Comparing or ranking categories: bars from zero ("yAxis":{"min":0}, or min unset when values
  fall below zero, which keeps zero on the axis), horizontal
  ("layout":"horizontal") when labels are long or there are many bars. Which categories
  changed most between two periods: bars of the change, ranked.
- Values whose spread is below 0.05: bars from zero would look alike, so draw a scatter or line
  with yAxis min and max unset, which the chart fits to the values, or each value's difference
  from a reference.
- How values changed over time: a line through every period, with at most about five series; for
  more series that each matter, a Grid of small charts, to which the server gives one value range
  when they share a unit.
- Measures of different units, such as counts and percentages, never share a chart: a Grid with
  one small chart per unit. Several charts each take a "title" naming their measure.
- Parts of a whole, also when the point is about a share of a total: stacked bars for the parts
  of several wholes, stacking the parts and never their total, or a pie or donut for one whole of
  up to six parts. Comparing the parts across
  categories: grouped bars.
- A decision that turns on conditions, such as when something must be reported or who approves
  it, or a process that branches: call draw_flowchart instead of render_ui, and the server lays
  it out. The flowchart is the decision as the passages give it, beyond the brief's point: every
  outcome a reader can reach and what that outcome requires of them, with each condition or
  exception as its own question, never as a list inside one box. Each question is one a reader
  can answer from the facts of their own situation.
- How a figure follows from the reader's own numbers: a calculator in a Card, with inputs bound
  to the data model, the passage's formula shown with Math and the result computed with calc,
  in a Row beside a label that names it and its unit. A TextField holds text even as a number
  field, and calc's + joins text, so multiply each TextField value by 1 where it is added:
  a * 1 + b * 1. A field starts empty, and arithmetic on empty text fails, so the result is '—'
  until every field has a value and no divisor is 0, and it is rounded to the decimals the
  passage's figures show:
  a == '' || b == '' || b * 1 == 0 ? '—' : round(a * 1 / (b * 1) * 100, 1).

Encoding:
- Value labels ("showValueLabels") only on bars of one series with at most about eight bars,
  where the reader compares exact figures; lines, scatters and charts of several series leave
  values to their tooltips and axis.
- Counts take "format":"number", which groups thousands and shortens values from 10,000 on, so
  value labels stay off counts that reach 10,000.
- A legend only for two or more series, or on a pie or donut, whose parts only it names. When
  the point is about one of two series, it takes "color":"info" and the other
  "color":"tertiary"; with more series, leave colours unset, so each keeps a hue of its own that
  the legend can name.
- Percentages arrive on a 0 to 100 scale: leave "format" unset and put % in the axis label.
- A series or category label keeps the source's words, as they name its category: leave out
  only words that every label shares.

When current_visual is given, the brief changes that visual: start from its operations, bind its
data to the brief's queries, and give the new surface a new surfaceId."""


def offered_ui(run: RunAgentInput) -> dict | None:
    """The guide, catalog and render tool a client offers, or None when it renders no visuals."""
    tools = run.tools or []
    if any(tool.name != RENDER_TOOL for tool in tools) or len(tools) > 1:
        raise ValueError("The frontend tools are invalid.")
    if not tools:
        return None
    guide = next((c.value for c in run.context or [] if c.description.startswith(GUIDE)), "")
    props = run.forwarded_props if isinstance(run.forwarded_props, dict) else {}
    offer = ((props.get("copilotkit") or {}).get("ui") or {}).get(surfaces.A2UI_VERSION) or {}
    catalog = next(iter(offer.get("inlineCatalogs") or []), None)
    if (
        not 0 < len(guide) <= MAX_GUIDE_CHARS
        or not isinstance(catalog, dict)
        or not isinstance(catalog.get("catalogId"), str)
        or not isinstance(catalog.get("components"), dict)
    ):
        raise ValueError("The generative UI offer is invalid.")
    return {
        "guide": guide,
        "catalog": catalog,
        "catalog_id": catalog["catalogId"],
        "tool_parameters": tools[0].parameters,
    }


@dataclass
class Drawn:
    """A checked surface, what it shows in words, and the source numbers it rests on."""

    activity: dict
    shown: str
    sources: list[int]


def _shown(operations: list[dict]) -> str:
    """What the surface shows, for the answer's prose to leave unsaid."""
    parts = []
    for node in surfaces.components(operations):
        kind = node.get("component")
        if kind == "Chart":
            data = (node.get("data") or {}).get("@path", "")
            parts.append(f"a {node.get('chartType', 'bar')} chart of {data[1:]}")
        elif kind == "Table":
            parts.append("a table")
        elif kind in ("Title", "Text") and isinstance(node.get("text"), str):
            parts.append(f"{kind.lower()} '{node['text'][:80]}'")
        elif kind in surfaces.INPUTS:
            parts.append(f"an input '{node.get('label', '')}'")
    return "; ".join(parts[:12])


async def _reply(model: object, messages: list) -> object:
    """The model's reply, asked once more after a call that stalled and answered nothing."""
    for stalls in (False, True):
        # A traced call leaves its span current, so its own task keeps that context.
        try:
            return await asyncio.create_task(model.ainvoke(messages))
        except Exception as error:
            if error_kind(error) != "timeout":
                raise
            if stalls:
                # A visual not drawn in time leaves the answer to its prose, which says so if asked.
                raise SurfaceRefused("The visual took too long to draw.") from error


def _operations(call: dict, ui: dict, queries: dict, allowed: set[str]) -> list[dict]:
    """The checked operations a call writes: a surface, or a flowchart that code draws."""
    if not isinstance(call["args"], dict):
        raise SurfaceRefused("The arguments were not valid JSON.")
    operations = call["args"].get("operations") or []
    if call.get("name") == FLOWCHART_TOOL:
        try:
            chart = flowchart.Flowchart.model_validate(call["args"])
        except ValidationError as error:
            reasons = [
                f"The flowchart's {'.'.join(str(part) for part in found['loc'])}: {found['msg']}."
                for found in error.errors()
            ]
            raise SurfaceRefused(" ".join(reasons)) from error
        operations = flowchart.surface(chart, f"flow-{uuid4().hex[:8]}")
    else:
        surfaces.opened(operations)
        if any(node["component"] == "Flowchart" for node in surfaces.components(operations)):
            # A flowchart written by hand would skip the rules its graph is checked against.
            raise SurfaceRefused("Call draw_flowchart for a decision, never in render_ui.")
    return surfaces.checked(operations, ui["catalog"], queries, allowed)


async def draw(
    brief: dict,
    ui: dict,
    results: dict[str, dict],
    sources: list[dict],
    question: str,
    language: str,
    current: list[dict] | None,
) -> Drawn:
    """The checked surface for the brief, or SurfaceRefused after the correction round."""
    keys = [key for key in brief.get("queries", []) if key in results]
    if any(results[key]["truncated"] for key in keys):
        raise SurfaceRefused("A query returns more rows than a visual can draw.")
    queries = datasets.with_turns({key: datasets.prepared(results[key]) for key in keys})
    # A source's number is its place in the answer's sources, counted from one.
    cited = [{**s, "n": n} for n, s in enumerate(sources, 1) if n in brief.get("sources", [])]
    numbers = [results[key]["source"] for key in keys if results[key].get("source")]
    # A query's own source holds its worksheet's title and notes, such as the year it covers.
    read = [sources[n - 1]["text"] for n in numbers if 0 < n <= len(sources)]
    allowed = surfaces.allowed_numbers(queries, [question, *(s["text"] for s in cited), *read])
    task = {
        "question": question,
        "point": brief.get("point", ""),
        "language": language,
        "queries": datasets.brief(queries),
        "passages": [{"n": s["n"], "text": s["text"][:6000]} for s in cited],
        "current_visual": current,
    }
    tools = [
        {
            "name": RENDER_TOOL,
            "description": "Render one generative UI surface with A2UI v1.0 operations.",
            "parameters": ui["tool_parameters"],
        },
        {
            "name": FLOWCHART_TOOL,
            "description": "Draw a decision as a flowchart, which the app lays out: its "
            "start, steps, questions with their labelled branches, and outcomes.",
            "parameters": flowchart.Flowchart.model_json_schema(),
        },
    ]
    # Medium effort chooses a visual's form reliably, where the alias's low effort does not.
    model = chat_model("chat", reasoning_effort="medium", timeout=CALL_SECONDS)
    model = model.bind_tools(tools, tool_choice="any")
    messages: list = [
        SystemMessage(f"{SYSTEM}\n\n{ui['guide']}"),
        HumanMessage(json.dumps(task, ensure_ascii=False)),
    ]
    reason = "The visual agent wrote no surface."
    for _ in range(ATTEMPTS):
        reply = await _reply(model, messages)
        call = next(iter([*reply.tool_calls, *reply.invalid_tool_calls]), None)
        if call is None:
            break
        try:
            operations = _operations(call, ui, queries, allowed)
        except SurfaceRefused as refused:
            reason = str(refused)
            refusal = ToolMessage(f"Refused: {reason} Correct it.", tool_call_id=call["id"] or "")
            messages += [reply, refusal]
            continue
        activity = surfaces.activity(operations, ui["catalog_id"])
        return Drawn(activity, _shown(operations), sorted({*numbers, *(s["n"] for s in cited)}))
    raise SurfaceRefused(reason)
