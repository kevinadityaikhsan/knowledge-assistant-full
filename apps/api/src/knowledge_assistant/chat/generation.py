"""Grounded answering with document queries, verified visuals and sandbox diagrams."""

import json
import logging
from collections.abc import Callable
from uuid import uuid4

from langchain_core.messages import AIMessageChunk, HumanMessage, SystemMessage, ToolMessage
from pydantic import ValidationError

from knowledge_assistant.chat.prompts import DRAW_VISUAL, QUERY_VISUAL, RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.tables.agent import TABLE_GUIDANCE, DescribeTable, RunSql, TableSession
from knowledge_assistant.visualizations import answer as visuals
from knowledge_assistant.visualizations import generate as diagram_gen
from knowledge_assistant.visualizations.apps import SYSTEM as DIAGRAM_SYSTEM
from knowledge_assistant.visualizations.apps import guidance
from knowledge_assistant.visualizations.matrix import CompareClauses
from knowledge_assistant.visualizations.models import UI_TOOL, FigureRefused

logger = logging.getLogger(__name__)

MAX_TOOL_CALLS = 8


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
    ui_available = bool(state.get("ui_available"))
    if has_tables:
        tools.extend([DescribeTable, RunSql])
        system += "\n\n" + TABLE_GUIDANCE
    passages = _has_passages(state)
    if ui_available and (has_tables or passages or _editing_diagram(state)):
        system += "\n\n" + DRAW_VISUAL
        if has_tables:
            tools.append(visuals.TOOL)
            system += "\n" + QUERY_VISUAL
        if passages:
            tools.append(CompareClauses)
            system += "\nUse CompareClauses for a matrix comparing requirements from passages."
        design = await guidance() if passages or _editing_diagram(state) else ""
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
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["analysis"].question,
        "visualization_requested": bool(state.get("visualization_requested")),
    }
    if state.get("current_visual"):
        task["current_visual"] = state["current_visual"]
    elif previous := state.get("visualization_context"):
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
    question: str,
    current_visual: list[dict],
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
    if name in {"Visualize", "CompareClauses"}:
        write({"event": "status", "data": {"step": "visualizing"}})
        try:
            content = (
                await visuals.visualize(args, session, sources, question, current_visual)
                if name == "Visualize"
                else visuals.compare(args, sources)
            )
        except FigureRefused as reason:
            logger.info("Visual refused: %s", reason)
            return f"Visual refused: {reason}", None
        built = diagram_gen.figure_activity(f"{call_id}-activity", content)
        summary = json.dumps(
            [
                {key: view[key] for key in ("form", "title", "caption", "sources", "facts")}
                for view in content["views"]
            ],
            ensure_ascii=False,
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


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    """Run the unified grounded agent loop and stream the final prose answer."""
    system, tools = await authoring_context(state, system)
    allowed = {tool["name"] if isinstance(tool, dict) else tool.__name__ for tool in tools}
    base_model = chat_model("chat", streaming=True, reasoning_effort=effort, timeout=180)
    bound_model = (
        base_model.bind_tools(tools, parallel_tool_calls=False, max_completion_tokens=16_000)
        if tools
        else base_model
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
    answer = ""
    calls = 0
    refusals = 0
    try:
        while not built_visual and refusals < 2 and tools and calls < MAX_TOOL_CALLS:
            write({"event": "status", "data": {"step": "writing", "effort": effort}})
            reply = await _stream_turn(bound_model, messages, lambda _: None)
            pending = [*reply.tool_calls, *reply.invalid_tool_calls]
            if not pending:
                answer = reply.text
                if answer:
                    write({"event": "token", "data": {"text": answer}})
                return _completed(answer, effort, sources, query_results, None)
            messages.append(reply)
            for call in pending:
                if calls >= MAX_TOOL_CALLS or built_visual or refusals >= 2:
                    text = "Finish the prose answer using the available evidence."
                elif call in reply.invalid_tool_calls:
                    text = (
                        "Visual refused: invalid JSON."
                        if call["name"] == "Visualize"
                        else "Tool arguments must be JSON."
                    )
                elif call["name"] not in allowed:
                    text = "That tool is unavailable for this request."
                else:
                    text, built_visual = await _execute_call(
                        call,
                        session,
                        sources,
                        query_results,
                        write,
                        state["question"],
                        state.get("current_visual", []),
                    )
                refusals += text.startswith("Visual refused:")
                calls += 1
                messages.append(ToolMessage(text, tool_call_id=call.get("id") or ""))
        write({"event": "status", "data": {"step": "writing", "effort": effort}})
        final = await _stream_turn(base_model, messages, write)
        if final.tool_calls or final.invalid_tool_calls:
            raise ValueError("The model returned an unavailable tool call.")
        answer = final.text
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
    return _completed(answer, effort, sources, query_results, visualization)


def _completed(
    answer: str, effort: str, sources: list[dict], results: dict, visualization: dict | None
) -> dict:
    return {
        "answer": answer,
        "status": "completed",
        "reasoning_effort": effort,
        "sources": sources,
        "query_results": results,
        "tool_call_ids": [],
        "visualization": visualization,
    }
