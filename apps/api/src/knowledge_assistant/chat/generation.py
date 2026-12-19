"""The answer loop: further searches, table queries and one visual, then the prose."""

import asyncio
import json
import logging
from collections.abc import Callable

from langchain_core.messages import (
    AIMessageChunk,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)
from pydantic import BaseModel, Field, ValidationError

from knowledge_assistant import tracing
from knowledge_assistant.chat import grounding
from knowledge_assistant.chat.analysis import visual_summary
from knowledge_assistant.chat.disagreements import told
from knowledge_assistant.chat.prompts import RESPONSE_STYLE, format_sources
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.retrieval.search import SEARCH_GUIDANCE, SearchDocuments, further
from knowledge_assistant.tables.queries import TABLE_GUIDANCE, DescribeTable, RunSql, TableSession
from knowledge_assistant.visualizations import surfaces, visual_agent
from knowledge_assistant.visualizations.surfaces import SurfaceRefused

logger = logging.getLogger(__name__)

# Searches and table calls an answer may make, apart from its one visual, a call of its own.
MAX_QUERIES = 8
# Model turns that may search, each a wait of its own, however many searches one turn holds.
MAX_SEARCH_TURNS = 3


class ShowVisual(BaseModel):
    """Show the reader one visual, drawn from the queries and passages named, after your answer."""

    point: str = Field(
        max_length=600,
        description="What the visual shows, in one sentence: it reads the passages and queries.",
    )
    queries: list[str] = Field(
        default_factory=list, max_length=4, description="Keys of the RunSql results it draws."
    )
    sources: list[int] = Field(
        default_factory=list, max_length=8, description="Numbers of the passages it rests on."
    )


VISUAL_GUIDANCE = """## Visual answers (ShowVisual)
ShowVisual has the visual agent draw one visual, such as a chart, a table, a side-by-side
comparison of rules, a flowchart or a calculator, from the queries and passages you name. Use it
when visualization_requested is true, when the question asks for a visual in any words, or when
visual_expected is true and the evidence holds what a visual would show. Otherwise answer in prose.
Write the answer in one or two sentences first, with its key value and no others, as the visual
shows the rest; then call ShowVisual, then write only what the visual leaves out, such as a caveat
or a definition the reader needs. Never describe the visual, repeat the values it shows beyond the
key one, or point to it, as in "shown below".
For figures from tables, query them with RunSql first and pass the query keys; for rules or steps
from passages, pass their source numbers. A visual of a change between two periods shows every
period between them, as the path is part of the change: query them all and make that path the
point. A visual that cannot be shown returns its reason: go on
in prose, and when the user asked for a visual, say in one sentence that it could not be drawn.
When current_visual is present, the latest message changes that visual: query its tables again
with RunSql when the change needs their data, then call ShowVisual with what to change."""

TOOLS_UNSEEN = "The prose never mentions tools or calls."

UNAVAILABLE = (
    "\nThe user requested a visual answer, but interactive visuals are unavailable for this run. "
    "Answer what the evidence supports in clear prose and note the limitation."
)
REMINDER = (
    "The user asked for a visual, and none was shown: call ShowVisual for the point of your "
    "answer now. What you wrote stays in the answer, so never write it again; after the visual, "
    "write only what both leave out."
)
EXPECTED_REMINDER = (
    "visual_expected is true, and no visual was shown: if the evidence holds what a visual would "
    "show, call ShowVisual for the point of your answer now. What you wrote stays in the answer, "
    "so never write it again; after the visual, write only what both leave out. Otherwise reply "
    "with nothing more."
)
NOTHING_TO_SHOW = (
    "\nThe user requested a visual answer, but no passage or table in scope holds what it would "
    "show. Say so in one sentence and answer what the evidence supports."
)


def _previous(state: dict) -> dict:
    return (state.get("visualization_context") or {}).get("visualization", {})


def _current_surface(state: dict) -> list[dict] | None:
    """The operations of the visual the latest message may change, without its queries' rows."""
    activities = _previous(state).get("activities", [])
    found = next((a for a in activities if a.get("activityType") == surfaces.ACTIVITY_TYPE), None)
    return surfaces.unfilled(found["content"]["operations"]) if found else None


async def authoring_context(state: dict, system: str) -> tuple[str, list]:
    """The system prompt and tools for what this answer has in scope."""
    tools: list = []
    # A further search follows what passages state, and no passages go to refine_search instead.
    if state.get("sources"):
        tools.append(SearchDocuments)
        system += "\n\n" + SEARCH_GUIDANCE
    if state.get("table_candidates"):
        tools += [DescribeTable, RunSql]
        system += "\n\n" + TABLE_GUIDANCE
    evidence = state.get("sources") or state.get("table_candidates")
    if state.get("ui") and evidence:
        tools.append(ShowVisual)
        system += "\n\n" + VISUAL_GUIDANCE
    elif state.get("visualization_requested"):
        system += NOTHING_TO_SHOW if state.get("ui") else UNAVAILABLE
    if tools:
        system += "\n\n" + TOOLS_UNSEEN
    return system + "\n\n" + RESPONSE_STYLE, tools


def _answer_context(state: dict, context: dict | None) -> dict:
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["analysis"].question,
        "visualization_requested": bool(state.get("visualization_requested")),
        "visual_expected": bool(state.get("draws")),
    }
    if _current_surface(state):
        task["current_visual"] = visual_summary(_previous(state))
    return task


async def _stream_turn(
    model: object, messages: list, write: Callable[[dict], None], before: str
) -> tuple[AIMessageChunk, str]:
    """One turn's reply and the text it wrote, set apart from the answer's text before it."""
    response: AIMessageChunk | None = None
    written = ""
    async for chunk in model.astream(messages):
        response = chunk if response is None else response + chunk
        text = chunk.text
        # A turn after a tool call starts a sentence, which the last one's marker must not touch.
        if text and not written and before and not before[-1].isspace() and not text[0].isspace():
            text = " " + text
        if text:
            written += text
            write({"event": "token", "data": {"text": text}})
    if response is None:
        raise ValueError("The model returned no answer.")
    if response.response_metadata.get("finish_reason") == "length":
        raise ValueError("The answer was cut off at its length limit.")
    return response, written


class Loop:
    """One answer's tool calls: their sources, query results and the visual shown."""

    def __init__(self, state: dict, write: Callable[[dict], None]) -> None:
        self.state = state
        self.write = write
        self.sources = list(state.get("sources", []))
        self.results = dict(state.get("query_results", {}))
        self.session = TableSession(state.get("table_candidates") or {})
        self.built: visual_agent.Drawn | None = None
        # The tables the visual's queries read, which a follow-up that changes it queries again.
        self.tables: list[dict] = []
        # One visual per answer, as the visual agent already had its correction round.
        self.visual_tried = False
        self.reminded = False
        self.calls = 0
        self.search_turns = 0
        # What further searches returned, which the answer's numbers may come from.
        self.searched: list[str] = []
        # Whether the answer's text has begun, which a visual follows.
        self.answered = False

    def reminder(self, tools: list) -> HumanMessage | None:
        """One reminder when a visual was asked for or expected and the answer ended without one."""
        asked = self.state.get("visualization_requested")
        if (
            self.reminded
            or self.visual_tried
            or ShowVisual not in tools
            or not (asked or self.state.get("draws"))
        ):
            return None
        self.reminded = True
        return HumanMessage(REMINDER if asked else EXPECTED_REMINDER)

    async def replies(self, reply: AIMessageChunk) -> list[ToolMessage]:
        """The messages answering one turn's tool calls, each run within the call budget."""
        found = []
        self.search_turns += any(c["name"] == SearchDocuments.__name__ for c in reply.tool_calls)
        for call in reply.tool_calls:
            visual = call["name"] == ShowVisual.__name__
            self.calls += not visual
            with tracing.tool_trace(call["name"], call.get("args")) as span:
                text = "Error: no calls left."
                if visual or self.calls <= MAX_QUERIES:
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
        if name == SearchDocuments.__name__:
            return await self._search(args)
        step = "querying" if name in ("DescribeTable", "RunSql") else "visualizing"
        self.write({"event": "status", "data": {"step": step}})
        if name == "DescribeTable":
            return self.session.describe(args)[0]
        if name == "RunSql":
            return await self.session.run_sql(args, self.results, self.sources)
        if name == ShowVisual.__name__:
            return await self._show(args)
        return f"Error: unknown tool '{name}'."

    def left(self, tools: list) -> list:
        """The tools the next turn may call, as calls, search turns and the visual are limited."""
        if self.visual_tried:
            return []
        if self.calls >= MAX_QUERIES and ShowVisual in tools:
            return [ShowVisual]
        searched = self.search_turns >= MAX_SEARCH_TURNS
        return [tool for tool in tools if not (searched and tool is SearchDocuments)]

    async def _search(self, args: dict) -> str:
        try:
            query = SearchDocuments.model_validate(args).query
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}"
        spaces = self.state["space_ids"]
        self.write({"event": "status", "data": {"step": "searching", "space_ids": spaces}})
        held = {source["chunk_id"] for source in self.sources if source.get("chunk_id")}
        found = await further(query, spaces, self.state.get("document_ids"), held)
        if not found:
            return "No further passage was found for this query."
        start = len(self.sources) + 1
        text = format_sources(found, start)
        self.sources += found
        if disagreements := await told(self.sources, start):
            listed = json.dumps(disagreements, ensure_ascii=False)
            text += f"\n\nsource_disagreements: {listed}"
        self.searched.append(text)
        return text

    async def _show(self, args: dict) -> str:
        if self.visual_tried:
            return "Error: an answer holds one visual."
        try:
            brief = ShowVisual.model_validate(args)
        except ValidationError as error:
            return f"Error: invalid arguments: {error.errors()[0]['msg']}"
        # The reader sees the answer's sentence before its visual, whatever order the model chose.
        if not self.answered:
            return "Not shown yet: write the answer in one or two sentences, then call ShowVisual."
        self.visual_tried = True
        try:
            drawn = await visual_agent.draw(
                brief.model_dump(),
                self.state["ui"],
                self.results,
                self.sources,
                self.state["question"],
                self.state["analysis"].language,
                _current_surface(self.state),
            )
        except SurfaceRefused as reason:
            logger.info("The visual was refused: %s", reason)
            return (
                f"Nothing was shown: {reason} Continue the answer in prose from where it stops, "
                "without repeating what it already says."
            )
        self.built = drawn
        self.tables = self._tables(brief.queries)
        # The reader sees the visual now, between the answer sentence and the details.
        self.write({"event": "activity", "data": drawn.activity})
        return (
            f"Shown to the reader: {drawn.shown}, after the sentences you wrote, which stay. "
            "Continue the answer from where it stops, without writing them again, with only what "
            "the sentences and the visual leave out."
        )

    def _tables(self, keys: list[str]) -> list[dict]:
        aliases = dict.fromkeys(
            a for key in keys for a in self.results.get(key, {}).get("tables", [])
        )
        return [
            {"alias": alias, "document_id": str(document["_id"]), "table": card["table"]}
            for alias in aliases
            if alias in self.session.offered
            for document, card in [self.session.offered[alias]]
        ]


def _visual_title(drawn: visual_agent.Drawn, state: dict) -> str:
    nodes = surfaces.components(drawn.activity["content"]["operations"])
    title = next((n.get("text") for n in nodes if n.get("component") == "Title"), None)
    previous = _previous(state).get("title")
    candidates = (title, previous, state["analysis"].question)
    return next(t.strip()[:160] for t in candidates if isinstance(t, str) and t.strip())


def _next_turn(base: object, tools: list) -> object:
    """The model for the next turn, unbound once no tool is left, as it may ignore a choice."""
    if not tools:
        return base.bind(max_completion_tokens=16_000)
    return base.bind_tools(tools, max_completion_tokens=16_000)


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    """Run the answer loop and stream the prose around the visual it shows."""
    system, tools = await authoring_context(state, system)
    write({"event": "status", "data": {"step": "writing", "effort": effort}})
    base = chat_model("chat", streaming=True, reasoning_effort=effort, timeout=180)
    model = base.bind_tools(tools, max_completion_tokens=16_000) if tools else base
    task = _answer_context(state, context)
    # The last field, as the model often overlooks it among the sources it is about.
    if disagreements := await told(state.get("sources", [])):
        task["source_disagreements"] = disagreements
    messages: list = [
        SystemMessage(system),
        HumanMessage(json.dumps(task, ensure_ascii=False)),
    ]
    loop = Loop(state, write)
    parts: list[str] = []
    closed = not tools
    try:
        while True:
            # A streamed call leaves its trace span current, so its own task keeps that context.
            reply, written = await asyncio.create_task(
                _stream_turn(model, messages, write, "".join(parts))
            )
            parts.append(written)
            if not reply.tool_calls and not reply.invalid_tool_calls:
                if (reminder := loop.reminder(tools)) is None:
                    break
                messages += [reply, reminder]
                continue
            if closed and not loop.visual_tried:
                raise ValueError("The model returned an unavailable tool call.")
            # A call after the visual ends the loop, so the visual stays the answer's.
            if closed:
                break
            loop.answered = bool("".join(parts).strip())
            messages += [reply, *await loop.replies(reply)]
            left = loop.left(tools)
            closed = not left
            model = _next_turn(base, left)
            write({"event": "status", "data": {"step": "writing", "effort": effort}})
    finally:
        await loop.session.close()
    given = "\n\n".join([messages[1].content, *loop.searched])
    evidence = grounding.allowed(given, loop.results)
    if missing := grounding.unsupported("".join(parts), evidence):
        # The reader sees the answer as written, and its trace keeps what no evidence holds.
        logger.info("An answer states numbers its evidence lacks: %s", ", ".join(missing))
        tracing.tag_trace({"untraced_numbers": " ".join(missing)})
    visualization = None
    if loop.built is not None:
        visualization = {
            "title": _visual_title(loop.built, state),
            "shown": loop.built.shown,
            "activities": [loop.built.activity],
            "sources": loop.built.sources,
            "tables": loop.tables,
        }
    return {
        "answer": "".join(parts),
        "status": "completed",
        "reasoning_effort": effort,
        "sources": loop.sources,
        "query_results": loop.results,
        "visualization": visualization,
    }
