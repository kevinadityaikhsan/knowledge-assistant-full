"""Grounded answering and visual loop over DuckDB, Visualize, CompareClauses and diagrams."""

import json
import logging
from collections.abc import Callable
from uuid import uuid4

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from knowledge_assistant import tracing
from knowledge_assistant.chat.prompts import RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.tables.agent import TABLE_GUIDANCE, DescribeTable, RunSql, TableSession
from knowledge_assistant.visualizations import answer as visual_answer
from knowledge_assistant.visualizations import generate as diagram_gen
from knowledge_assistant.visualizations.apps import SYSTEM as DIAGRAM_SYSTEM
from knowledge_assistant.visualizations.apps import guidance
from knowledge_assistant.visualizations.models import UI_TOOL, FigureRefused

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 8
MAX_VISUAL_REFUSALS = 2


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
    has_tables = bool(state.get("table_candidates") or state.get("passage_tables"))
    has_passages = _has_passages(state)
    ui_available = bool(state.get("ui_available"))
    if has_tables:
        tools.extend([DescribeTable, RunSql])
        system += "\n\n" + TABLE_GUIDANCE
    if ui_available and (has_tables or has_passages or _editing_diagram(state)):
        if has_tables:
            tools.append(visual_answer.VISUALIZE_TOOL)
            system += "\n\n" + visual_answer.VISUALIZE_GUIDANCE
        if has_passages:
            tools.append(visual_answer.COMPARE_TOOL)
            system += "\n\n" + visual_answer.COMPARE_GUIDANCE
        if has_passages or _editing_diagram(state):
            design = await guidance()
            if design:
                tools.append(UI_TOOL)
                system = DIAGRAM_SYSTEM + "\n\n## Design reference\n" + design + "\n\n" + system
    elif state.get("visualization_requested"):
        system += (
            "\nThe user requested a visual answer, but interactive visuals are unavailable for "
            "this run. Answer what the evidence supports in clear prose and note the limitation."
        )
    system += "\n\n" + RESPONSE_STYLE
    return system, tools


def _answer_context(state: dict, context: dict | None, include_visual: bool) -> dict:
    visual_followup = bool(
        getattr(state["analysis"], "follows_visual", False) and state.get("current_visual")
    )
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["question"] if visual_followup else state["analysis"].question,
        "visualization_requested": bool(state.get("visualization_requested")),
    }
    if state.get("current_visual"):
        task["current_visual"] = state["current_visual"]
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


async def _run_visualize(
    args: dict,
    call_id: str,
    session: TableSession,
    sources: list[dict],
    query_results: dict[str, dict],
    current_visual: dict | None,
    refusals: list[int],
) -> tuple[str, dict | None]:
    if refusals[0] >= MAX_VISUAL_REFUSALS:
        return (
            "No visual was drawn after repeated refusals. Answer in prose from the documents.",
            None,
        )
    try:
        summary, content = await visual_answer.materialize_visual(
            args, session, sources, query_results, current_visual
        )
    except FigureRefused as reason:
        refusals[0] += 1
        logger.info("Visualize refused (%d): %s", refusals[0], reason)
        if refusals[0] >= MAX_VISUAL_REFUSALS:
            msg = (
                f"Visual refused: {reason} Stop retrying and answer in prose stating what the "
                "documents hold."
            )
            return msg, None
        return f"Visual refused: {reason}", None
    return summary, visual_answer.activity(f"{call_id}-activity", content)


async def _execute_call(
    call: dict,
    session: TableSession,
    sources: list[dict],
    query_results: dict[str, dict],
    current_visual: dict | None,
    refusals: list[int],
    write: Callable[[dict], None],
) -> tuple[str, dict | None]:
    """Run one tool call inside the loop and return its tool reply and optional activity."""
    name = call["name"]
    args = call.get("args") if isinstance(call.get("args"), dict) else {}
    call_id = call.get("id") or uuid4().hex
    if name == "DescribeTable":
        write({"event": "status", "data": {"step": "querying"}})
        reply, _ = session.describe(args)
        return reply, None
    if name == "RunSql":
        write({"event": "status", "data": {"step": "querying"}})
        reply, added, _ = await session.run_sql(
            args, query_results, len(sources) + 1, existing_sources=sources
        )
        sources.extend(added)
        return reply, None
    if name == visual_answer.VISUALIZE_TOOL_NAME:
        write({"event": "status", "data": {"step": "visualizing"}})
        return await _run_visualize(
            args, call_id, session, sources, query_results, current_visual, refusals
        )
    if name == visual_answer.COMPARE_TOOL_NAME:
        write({"event": "status", "data": {"step": "visualizing"}})
        try:
            summary, content = visual_answer.materialize_clauses(args, sources)
        except FigureRefused as reason:
            logger.info("CompareClauses refused: %s", reason)
            return f"Matrix refused: {reason}", None
        return summary, visual_answer.activity(f"{call_id}-activity", content)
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
    current_visual: dict | None,
    refusals: list[int],
    write: Callable[[dict], None],
    messages: list,
) -> tuple[dict | None, int]:
    """Execute one turn's tool calls within the remaining budget and append ToolMessages."""
    visual_built: dict | None = None
    for call in reply.tool_calls[:budget]:
        reply_text, built = await _execute_call(
            call, session, sources, query_results, current_visual, refusals, write
        )
        if built is not None:
            visual_built = built
        messages.append(ToolMessage(reply_text, tool_call_id=call.get("id") or ""))
    for bad in reply.invalid_tool_calls:
        messages.append(
            ToolMessage(
                "Error: tool arguments were not valid JSON.",
                tool_call_id=bad.get("id") or "",
            )
        )
    return visual_built, len(reply.tool_calls) + len(reply.invalid_tool_calls)


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    """Run the unified grounded agent loop and stream the final prose answer."""
    system, tools = await authoring_context(state, system)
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
    current_visual = state.get("current_visual")
    session = TableSession(state.get("table_candidates") or {}, state.get("passage_tables") or {})
    built_visual: dict | None = None
    answer_parts: list[str] = []
    refusals = [0]
    calls = 0
    turns = 0
    tool_names: list[str] = []
    try:
        while True:
            turns += 1
            model = bound_model if tools and calls < MAX_TOOL_CALLS else base_model
            reply = await _stream_turn(model, messages, write)
            if reply.text:
                answer_parts.append(reply.text)
            if not reply.tool_calls and not reply.invalid_tool_calls:
                break
            if not tools:
                raise ValueError("The model returned an unavailable tool call.")
            tool_names.extend(c.get("name", "") for c in reply.tool_calls[: MAX_TOOL_CALLS - calls])
            messages.append(reply)
            turn_visual, used = await _run_turn_tools(
                reply,
                MAX_TOOL_CALLS - calls,
                session,
                sources,
                query_results,
                current_visual,
                refusals,
                write,
                messages,
            )
            if turn_visual is not None:
                built_visual = turn_visual
            calls += used
            write({"event": "status", "data": {"step": "writing", "effort": effort}})
    finally:
        await session.close()
    tracing.tag_trace(
        {
            "answer_turns": str(turns),
            "tool_calls": ",".join(tool_names) or "none",
            "visual_refusals": str(refusals[0]),
        }
    )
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
