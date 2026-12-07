"""The visual agent: one A2UI surface for an answer's point, written from CopilotKit's guide."""

import asyncio
import json
import logging
from dataclasses import dataclass

from ag_ui.core import RunAgentInput
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.visualizations import surfaces
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

logger = logging.getLogger(__name__)

RENDER_TOOL = "render_ui"
# CopilotKit names its guide's context entry so, and the guide lists the catalog's components.
GUIDE = "Generative UI guide"
MAX_GUIDE_CHARS = 80_000
# A refused surface gets one corrected call before the answer goes on without it.
ATTEMPTS = 2

SYSTEM = """You draw the one visual that supports an answer at work, as a generative UI surface.
Call render_ui once, with target "chat", using only the components and functions in the guide.

Show the point of the brief so the reader can use it: no decoration, one surface, short labels
and a title, and no prose, citations or sources inside it, since the answer's text carries them.
Write labels in the answer's language and every number in English notation.

Data:
- Bind a chart to one query: "data":{"@path":"<path>"}, with xKey and series from its columns.
  A key ending in _periods holds another query's rows by period, for a line over time, and one
  ending in _by_<column> holds them with a column per value of that column, for stacked or
  grouped bars and a grid.
- Draw a table from a query's table_path, whose rows hold grouped text by column name: give the
  Table "columns" with the labels of the columns the point needs and
  "children":{"componentId":"<row id>","path":"<table_path>"}, and give that TableRow one
  TableCell per column with "text":{"@path":"<column name>"}. Leave out columns that repeat one
  value on every row, and say that value in the title instead.
- Leave pixel sizes such as yAxis.width and height unset: the components fit them to the data,
  while a fixed size can crowd a phone screen.
- Never copy a value you can bind. A number you write in text or a formula must appear in the
  queries, the passages or the question.

Form, from each value column's profile (smallest, largest, spread as a share of the largest):
- Bars and areas compare sizes, so their axis starts at zero: set "yAxis":{"min":0}.
- When the spread is below 0.05, bars from zero look alike: use a line or scatter with a yAxis
  fitted to the values, or show each value's difference from a reference.
- A line shows change over periods; a pie or donut shows up to six parts of one whole.
- Stacked bars show parts that add up to each bar's whole: stack the parts, never their total.
- A table serves exact values read across several columns; a few headline values can be cards.
- A calculator serves a formula a passage states: inputs bound to the data model, and results
  computed with calc from the passage's formula. A TextField holds text even as a number field,
  and calc's + joins text, so multiply each TextField value by 1 where it is added: a * 1 + b * 1.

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
    nodes = [
        node
        for op in operations
        for key in ("createSurface", "updateComponents")
        for node in (op.get(key) or {}).get("components") or []
    ]
    parts = []
    for node in nodes:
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
    queries = surfaces.with_turns({key: surfaces.prepared(results[key]) for key in keys})
    # A source's number is its place in the answer's sources, counted from one.
    cited = [{**s, "n": n} for n, s in enumerate(sources, 1) if n in brief.get("sources", [])]
    numbers = [results[key]["source"] for key in keys if results[key].get("source")]
    allowed = surfaces.allowed_numbers(queries, [question, *(s["text"] for s in cited)])
    task = {
        "question": question,
        "point": brief.get("point", ""),
        "language": language,
        "queries": surfaces.brief(queries),
        "passages": [{"n": s["n"], "text": s["text"][:6000]} for s in cited],
        "current_visual": current,
    }
    tool = {
        "name": RENDER_TOOL,
        "description": "Render one generative UI surface with A2UI v1.0 operations.",
        "parameters": ui["tool_parameters"],
    }
    model = chat_model("visualize", timeout=180).bind_tools([tool], tool_choice=RENDER_TOOL)
    messages: list = [
        SystemMessage(f"{SYSTEM}\n\n{ui['guide']}"),
        HumanMessage(json.dumps(task, ensure_ascii=False)),
    ]
    reason = "The visual agent wrote no surface."
    for _ in range(ATTEMPTS):
        # A traced call leaves its span current, so its own task keeps that context.
        reply = await asyncio.create_task(model.ainvoke(messages))
        call = next(iter(reply.tool_calls), None)
        if call is None:
            break
        try:
            operations = surfaces.checked(
                call["args"].get("operations") or [], ui["catalog"], queries, allowed
            )
        except SurfaceRefused as refused:
            reason = str(refused)
            refusal = ToolMessage(f"Refused: {reason} Correct it.", tool_call_id=call["id"])
            messages += [reply, refusal]
            continue
        activity = surfaces.activity(operations, ui["catalog_id"])
        return Drawn(activity, _shown(operations), sorted({*numbers, *(s["n"] for s in cited)}))
    raise SurfaceRefused(reason)
