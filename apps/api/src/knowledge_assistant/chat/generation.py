"""The answer loop: table queries, visual answers, clause matrices and diagrams, then the prose."""

import asyncio
import json
import logging
from collections.abc import Callable
from uuid import uuid4

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from knowledge_assistant import tracing
from knowledge_assistant.chat.prompts import RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.tables.queries import TABLE_GUIDANCE, DescribeTable, RunSql, TableSession
from knowledge_assistant.visualizations import charts, diagrams, matrix, statements
from knowledge_assistant.visualizations.models import UI_TOOL, VISUAL_TYPE, FigureRefused

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 8
# A refused Visualize call gets one corrected call before the answer goes on without a visual.
MAX_REFUSALS = 2

VISUAL_GUIDANCE = """## Visual answers (Visualize)
Visualize draws the answer to a question about table data from one SQL query per view, which it
runs itself. Call it, without RunSql first, when:
- visualization_requested is true (the user turned on Visualize);
- the question asks, in any words, for a chart, graph, table, visual, dashboard or overview;
- visual_expected is true and the tables hold the figures, even when a passage states some.
Otherwise answer in prose, with a single value in bold. When visualization_requested is true and
nothing in the tables can be charted, say why in one sentence.
Set task to what the question asks; x names the items or the periods and y the value columns, and
for a trend over period columns y lists those columns in order. When the y columns are periods,
set measure to what their values measure. Set focus only to the items the question is about, and
form only to a form the user named. For a dashboard or overview, pass two or three views, each with
a short title stating its point.
A refused call draws nothing and returns its reason and the options the table holds: make one
corrected call that follows an option. After a second refusal, answer in prose with what the
documents hold, and when the user asked for a visual, say in one sentence that it could not be
drawn. The prose never mentions tools, calls or refusals, nor what a drawn chart cannot show.
When current_visual is present, the latest message changes that visual: start from its sql.
When two readings of the latest message would draw different visuals and neither the reply nor
the conversation settles it, ask one short question naming both readings and draw nothing.
When a visual is drawn, write one or two sentences that answer the question from the facts in
the reply, and one more only for a caveat the reader needs. Never describe the chart, and repeat
no value it labels beyond the key one."""

MATRIX_GUIDANCE = """## Clause matrices (CompareClauses)
CompareClauses compares what the passages say, such as duties or conditions, across rows and
columns. Each cell quotes the shortest exact passage text stating its point, under the heading the
quotation sits under; the server keeps only quotations it finds there. Use it when the question
asks to compare rules or responsibilities side by side, then write one or two sentences on the
main difference."""

UNDRAWABLE = (
    "The user turned on Visualize, but no table in scope holds values to chart: say so in one "
    "sentence and answer in prose."
)


def _passages(state: dict) -> bool:
    return any(not source.get("worksheet") for source in state.get("sources", []))


def _previous(state: dict) -> dict:
    return (state.get("visualization_context") or {}).get("visualization", {})


def _diagram(state: dict) -> dict | None:
    activities = _previous(state).get("activities", [])
    return next((a for a in activities if a.get("activityType") == "open-generative-ui"), None)


def _current_visual(state: dict) -> dict | None:
    activities = _previous(state).get("activities", [])
    found = next((a for a in activities if a.get("activityType") == VISUAL_TYPE), None)
    return found["content"].get("state") if found else None


async def _with_diagrams(system: str, tools: list) -> str:
    """The prompt with the diagram tool and its design reference, or saying it is unavailable."""
    if design := await diagrams.guidance():
        tools.append(UI_TOOL)
        return diagrams.SYSTEM + "\n\n## Design reference\n" + design + "\n\n" + system
    return system + "\nDiagrams are unavailable now: say so if the user asks for one."


async def authoring_context(state: dict, system: str) -> tuple[str, list]:
    """The system prompt and tools for what this answer has in scope."""
    if state["analysis"].intent == "catalog":
        return system + "\n\n" + RESPONSE_STYLE, []
    tools: list = []
    tables = bool(state.get("table_candidates"))
    if tables:
        tools += [DescribeTable, RunSql]
        system += "\n\n" + TABLE_GUIDANCE
    if state.get("ui_available"):
        if tables:
            tools.append(charts.TOOL)
            system += "\n\n" + VISUAL_GUIDANCE
        elif state.get("visualization_requested") and not _passages(state):
            system += "\n" + UNDRAWABLE
        if _passages(state):
            tools.append(matrix.TOOL)
            system += "\n\n" + MATRIX_GUIDANCE
        if _passages(state) or _diagram(state):
            system = await _with_diagrams(system, tools)
    elif state.get("visualization_requested"):
        system += (
            "\nThe user requested a visual answer, but interactive visuals are unavailable for "
            "this run. Answer what the evidence supports in clear prose and note the limitation."
        )
    return system + "\n\n" + RESPONSE_STYLE, tools


def _answer_context(state: dict, context: dict | None) -> dict:
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["analysis"].question,
        "visualization_requested": bool(state.get("visualization_requested")),
        "visual_expected": bool(state.get("draws")),
    }
    if current := _current_visual(state):
        task["current_visual"] = {key: value for key, value in current.items() if key != "colors"}
    elif diagram := _diagram(state):
        task["selected_diagram"] = json.dumps(diagram["content"], ensure_ascii=False)[:64_000]
    return task


async def _stream_turn(
    model: object, messages: list, write: Callable[[dict], None]
) -> AIMessageChunk:
    response: AIMessageChunk | None = None
    async for chunk in model.astream(messages):
        response = chunk if response is None else response + chunk
        if chunk.text:
            write({"event": "token", "data": {"text": chunk.text}})
    if response is None:
        raise ValueError("The model returned no answer.")
    if response.response_metadata.get("finish_reason") == "length":
        raise ValueError("The answer was cut off at its length limit.")
    return response


class Loop:
    """One answer's tool calls: their sources, query results, the drawn visual and refusals."""

    def __init__(self, state: dict, write: Callable[[dict], None]) -> None:
        self.write = write
        self.sources = list(state.get("sources", []))
        self.results = dict(state.get("query_results", {}))
        self.session = TableSession(state.get("table_candidates") or {})
        self.colors = (_current_visual(state) or {}).get("colors", {})
        self.language = getattr(state["analysis"], "language", "en")
        self.built: dict | None = None
        self.refusals = 0
        self.calls = 0

    async def replies(self, reply: AIMessageChunk) -> list[ToolMessage]:
        """The messages answering one turn's tool calls, each run within the call budget."""
        found = []
        for call in reply.tool_calls:
            self.calls += 1
            with tracing.tool_trace(call["name"], call.get("args")) as span:
                text = "Error: no calls left."
                if self.calls <= MAX_TOOL_CALLS:
                    text = await self.call(call)
                if span is not None:
                    span.set_outputs(text)
            found.append(ToolMessage(text, tool_call_id=call.get("id") or ""))
        return found + [
            ToolMessage("Error: arguments were not valid JSON.", tool_call_id=bad.get("id") or "")
            for bad in reply.invalid_tool_calls
        ]

    async def call(self, call: dict) -> str:
        """Runs one tool call and returns the reply the model reads."""
        name = call["name"]
        args = call.get("args") if isinstance(call.get("args"), dict) else {}
        step = "querying" if name in ("DescribeTable", "RunSql") else "visualizing"
        self.write({"event": "status", "data": {"step": step}})
        if name == "DescribeTable":
            return self.session.describe(args)[0]
        if name == "RunSql":
            return await self.session.run_sql(args, self.results, self.sources, self.language)
        try:
            return await self._draw(name, args, call.get("id") or uuid4().hex)
        except FigureRefused as reason:
            logger.info("%s refused: %s", name, reason)
            self.refusals += name == charts.TOOL_NAME
            if self.refusals >= MAX_REFUSALS:
                return f"Nothing was drawn: {reason} Answer in prose with what the documents hold."
            return f"Nothing was drawn: {reason} Call {name} once more, following one option."
        except (ValidationError, ValueError) as error:
            return f"Nothing was drawn: {error} Call {name} once more with corrected arguments."

    async def _draw(self, name: str, args: dict, call_id: str) -> str:
        if name == charts.TOOL_NAME:
            reply, content = await charts.visualize(
                args, self.session, self.results, self.sources, self.colors, self.language
            )
        elif name == matrix.TOOL_NAME:
            reply, content = matrix.compare(args, self.sources)
        elif name == UI_TOOL["name"]:
            self.built = diagrams.activity({"id": call_id, "name": name, "args": args})
            return "Diagram ready. Write concise prose stating the takeaway and caveats."
        else:
            return f"Error: unknown tool '{name}'."
        self.built = charts.activity(f"{call_id}-activity", content)
        return reply


def _visual_title(built: dict, state: dict) -> str:
    title = built.get("content", {}).get("title")
    previous = _previous(state).get("title")
    return next(t.strip()[:160] for t in (title, previous, state["analysis"].question) if t)


def _next_turn(base: object, tools: list, closed: bool) -> object:
    """The model for the next turn, without tools once closed, as a model may ignore a choice."""
    if closed:
        return base.bind(max_completion_tokens=16_000)
    return base.bind_tools(tools, max_completion_tokens=16_000)


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    """Run the answer loop and stream the prose, which follows any visual it draws."""
    system, tools = await authoring_context(state, system)
    write({"event": "status", "data": {"step": "writing", "effort": effort}})
    # Terra draws reliably, while luna writes prose as well at a tenth of the price.
    alias = "visualize" if state.get("draws") else "chat"
    base = chat_model(alias, streaming=True, reasoning_effort=effort, timeout=180)
    bound = list(tools)
    model = base.bind_tools(bound, max_completion_tokens=16_000) if bound else base
    messages: list = [
        SystemMessage(system),
        HumanMessage(json.dumps(_answer_context(state, context), ensure_ascii=False)),
    ]
    loop = Loop(state, write)
    parts: list[str] = []
    closed = not bound
    try:
        while True:
            # A streamed call leaves its trace span current, so its own task keeps that context.
            reply = await asyncio.create_task(_stream_turn(model, messages, write))
            parts.append(reply.text)
            if not reply.tool_calls and not reply.invalid_tool_calls:
                break
            if closed and loop.built is None:
                raise ValueError("The model returned an unavailable tool call.")
            # A call after the visual is drawn ends the loop, so the visual stays the answer.
            if closed:
                break
            messages += [reply, *await loop.replies(reply)]
            if loop.refusals >= MAX_REFUSALS:
                bound = [tool for tool in bound if tool is not charts.TOOL]
            closed = loop.built is not None or loop.calls >= MAX_TOOL_CALLS
            model = _next_turn(base, bound, closed)
            write({"event": "status", "data": {"step": "writing", "effort": effort}})
    finally:
        await loop.session.close()
    prose = "".join(parts)
    visualization = None
    if loop.built is not None:
        content = loop.built["content"]
        if content.get("views"):
            content["state"]["untraceable"] = statements.untraceable(
                prose, state["question"], content, loop.results, loop.sources
            )
        visualization = {
            "title": _visual_title(loop.built, state),
            "activities": [loop.built],
            "view": {"state": {}},
        }
    return {
        "answer": prose,
        "status": "completed",
        "reasoning_effort": effort,
        "sources": loop.sources,
        "query_results": loop.results,
        "tool_call_ids": [],
        "visualization": visualization,
    }
