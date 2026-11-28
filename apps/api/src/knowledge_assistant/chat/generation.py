"""Unified grounded answering and visual authoring loop over DuckDB, BuildVisual and diagrams."""

import json
import logging
from collections.abc import Callable
from uuid import uuid4

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from knowledge_assistant.chat.prompts import RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.tables.agent import TABLE_GUIDANCE, DescribeTable, RunSql, TableSession
from knowledge_assistant.visualizations import generate as diagram_gen
from knowledge_assistant.visualizations import visual
from knowledge_assistant.visualizations.apps import SYSTEM as DIAGRAM_SYSTEM
from knowledge_assistant.visualizations.apps import guidance
from knowledge_assistant.visualizations.models import UI_TOOL, FigureRefused

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 8
TOOL_LOOP_RULE = (
    "Call any needed data or visual tools before writing the final prose answer. "
    "Never promise a chart, table or diagram in prose unless the tool call succeeded in this turn."
)


def _has_passages(state: dict) -> bool:
    return any(not source.get("worksheet") for source in state.get("sources", []))


def _editing_diagram(state: dict) -> bool:
    previous = (state.get("visualization_context") or {}).get("visualization", {})
    return any(
        item.get("activityType") == "open-generative-ui" for item in previous.get("activities", [])
    )


async def authoring_context(state: dict, system: str) -> tuple[str, list]:
    """Assemble the system prompt and tool list from what this run actually has in scope."""
    if state["analysis"].intent == "catalog":
        return system + "\n\n" + RESPONSE_STYLE, []
    tools: list = []
    has_tables = bool(state.get("table_candidates"))
    has_sources = bool(state.get("sources"))
    ui_available = bool(state.get("ui_available"))
    if has_tables:
        tools.extend([DescribeTable, RunSql])
        system += "\n\n" + TABLE_GUIDANCE
    if ui_available and (has_sources or has_tables):
        tools.append(visual.VISUAL_TOOL)
        system += "\n\n" + visual.VISUAL_GUIDANCE
        if _has_passages(state) or _editing_diagram(state):
            design = await guidance()
            if design:
                tools.append(UI_TOOL)
                system = DIAGRAM_SYSTEM + "\n\n## Design reference\n" + design + "\n\n" + system
    elif state.get("visualization_requested"):
        system += (
            "\nThe user requested a visual answer, but interactive visuals are unavailable for "
            "this run. Answer what the evidence supports in clear prose and note the limitation."
        )
    if tools:
        if state.get("visualization_requested"):
            system += (
                "\nThe user explicitly requested a visual answer. Build a grounded visual with "
                "BuildVisual (or generateSandboxedUi for a process diagram) if the evidence "
                "supports one; otherwise explain the evidence gap plainly."
            )
        system += "\n\n" + TOOL_LOOP_RULE
    system += "\n\n" + RESPONSE_STYLE
    return system, tools


def _answer_context(state: dict, context: dict | None, include_visual: bool) -> dict:
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["analysis"].question,
        "visualization_requested": bool(state.get("visualization_requested")),
    }
    if previous := state.get("visualization_context"):
        task["selected_visual"] = {"controls": previous["visualization"].get("view", {})}
        if include_visual:
            task["selected_visual"]["title"] = previous["visualization"].get("title", "")
            task["selected_visual"]["source"] = json.dumps(
                previous["visualization"].get("activities", []), ensure_ascii=False
            )[:64_000]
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
    return response


async def _execute_call(
    call: dict,
    session: TableSession,
    sources: list[dict],
    query_results: dict[str, dict],
    write: Callable[[dict], None],
) -> tuple[str, dict | None]:
    """Run one tool call inside the unified loop and return its message text and optional visual."""
    name = call["name"]
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    call_id = call.get("id") or uuid4().hex
    if name == "DescribeTable":
        write({"event": "status", "data": {"step": "querying"}})
        reply, _ = session.describe(args)
        return reply, None
    if name == "RunSql":
        write({"event": "status", "data": {"step": "querying"}})
        reply, added, _ = await session.run_sql(args, query_results, len(sources) + 1)
        sources.extend(added)
        return reply, None
    if name == visual.VISUAL_TOOL_NAME:
        write({"event": "status", "data": {"step": "visualizing"}})
        try:
            content = visual.materialize(args, sources, query_results)
        except FigureRefused as reason:
            logger.info("BuildVisual refused: %s", reason)
            hint = visual.describe_results(sources, query_results)
            return f"Visual refused: {reason}{hint}", None
        built = visual.activity(f"{call_id}-activity", content)
        summary = (
            f"Visual ready: {content['title']} ({len(content['blocks'])} block(s), "
            f"sources {content['sources']}). Write concise prose summarizing the takeaway "
            "and caveats without repeating the visual as a Markdown table."
        )
        return summary, built
    if name == UI_TOOL["name"]:
        write({"event": "status", "data": {"step": "visualizing"}})
        try:
            built = diagram_gen.activity({"id": call_id, "name": name, "args": args})
        except (ValidationError, ValueError) as error:
            return f"Diagram refused: {error}", None
        return "Diagram ready. Write concise prose summarizing the takeaway and caveats.", built
    return f"Error: unknown tool '{name}'.", None


def _visual_title(built: dict, state: dict) -> str:
    content = built.get("content", {})
    if isinstance(content.get("title"), str) and content["title"].strip():
        return content["title"].strip()[:160]
    previous = (state.get("visualization_context") or {}).get("visualization", {})
    if isinstance(previous.get("title"), str) and previous["title"].strip():
        return previous["title"].strip()[:160]
    return state["analysis"].question[:160]


async def _run_turn_tools(
    reply: AIMessageChunk,
    budget: int,
    session: TableSession,
    sources: list[dict],
    query_results: dict[str, dict],
    write: Callable[[dict], None],
    messages: list,
) -> tuple[dict | None, bool, int]:
    """Execute one turn's tool calls within the remaining budget and append ToolMessages."""
    visual_built: dict | None = None
    ran_visual_only = bool(reply.tool_calls)
    for call in reply.tool_calls[:budget]:
        if call["name"] not in {visual.VISUAL_TOOL_NAME, UI_TOOL["name"]}:
            ran_visual_only = False
        reply_text, built = await _execute_call(call, session, sources, query_results, write)
        if built is not None:
            visual_built = built
        else:
            ran_visual_only = False
        messages.append(ToolMessage(reply_text, tool_call_id=call.get("id") or ""))
    for bad in reply.invalid_tool_calls:
        ran_visual_only = False
        messages.append(
            ToolMessage(
                "Error: tool arguments were not valid JSON.",
                tool_call_id=bad.get("id") or "",
            )
        )
    count = len(reply.tool_calls) + len(reply.invalid_tool_calls)
    return visual_built, ran_visual_only, count


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    """Run the unified grounded agent loop and stream the final prose answer."""
    system, tools = await authoring_context(state, system)
    if (
        not state.get("effort_override")
        and state.get("visualization_requested")
        and effort == "low"
    ):
        effort = "medium"
    write({"event": "status", "data": {"step": "writing", "effort": effort}})
    base_model = chat_model("chat", streaming=True, reasoning_effort=effort, timeout=180)
    bound_model = (
        base_model.bind_tools(tools, max_completion_tokens=16_000) if tools else base_model
    )
    task = _answer_context(state, context, bool(tools))
    messages: list = [
        SystemMessage(system),
        HumanMessage(json.dumps(task, ensure_ascii=False)),
    ]
    sources = list(state.get("sources", []))
    query_results = dict(state.get("query_results", {}))
    session = TableSession(state.get("table_candidates") or {})
    built_visual: dict | None = None
    answer_parts: list[str] = []
    calls = 0
    try:
        while True:
            model = bound_model if tools and calls < MAX_TOOL_CALLS else base_model
            reply = await _stream_turn(model, messages, write)
            if reply.text:
                answer_parts.append(reply.text)
            if not reply.tool_calls and not reply.invalid_tool_calls:
                break
            if not tools:
                raise ValueError("The model returned an unavailable tool call.")
            messages.append(reply)
            turn_visual, visual_only, used = await _run_turn_tools(
                reply, MAX_TOOL_CALLS - calls, session, sources, query_results, write, messages
            )
            if turn_visual is not None:
                built_visual = turn_visual
            calls += used
            # If the model already streamed prose alongside a valid visual call, finish cleanly.
            if visual_only and built_visual is not None and "".join(answer_parts).strip():
                break
            write({"event": "status", "data": {"step": "writing", "effort": effort}})
    finally:
        await session.close()
    visualization = (
        {
            "title": _visual_title(built_visual, state),
            "activities": [built_visual],
            "view": {"state": {}},
        }
        if built_visual is not None
        else None
    )
    return {
        "answer": "".join(answer_parts),
        "status": "completed",
        "reasoning_effort": effort,
        "sources": sources,
        "query_results": query_results,
        "tool_call_ids": [],
        "visualization": visualization,
    }
