"""Stream model text and interactive-answer tool calls in conversational order."""

import json
from collections.abc import Callable
from uuid import uuid4

from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat.prompts import RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.visualizations.apps import SYSTEM, guidance
from knowledge_assistant.visualizations.generate import activity
from knowledge_assistant.visualizations.models import UI_TOOL


class ToolStream:
    def __init__(self, write: Callable[[dict], None]) -> None:
        self.write = write
        self.calls: dict[int, dict] = {}
        self.message_id = str(uuid4())

    def emit(self, event: dict) -> None:
        self.write({"event": "protocol", "data": event})

    def append(self, part: dict) -> None:
        index = part.get("index") or 0
        if index not in self.calls:
            if (
                len(self.calls) >= 3
                or part.get("name") != "generateSandboxedUi"
                or not part.get("id")
            ):
                raise ValueError("The model returned an unsupported frontend tool call.")
            self.calls[index] = {"id": part["id"], "size": 0}
            self.emit(
                {
                    "type": "TOOL_CALL_START",
                    "toolCallId": part["id"],
                    "toolCallName": part["name"],
                    "parentMessageId": self.message_id,
                }
            )
        call = self.calls[index]
        if args := part.get("args"):
            call["size"] += len(args)
            if call["size"] > 128_000:
                raise ValueError("The interactive answer exceeds its code limit.")
            self.emit({"type": "TOOL_CALL_ARGS", "toolCallId": call["id"], "delta": args})


async def authoring_context(state: dict, system: str) -> tuple[str, list[dict]]:
    """The system prompt and tools for the answer; the interactive-answer tool needs a client that
    renders it, sources and a visual decision."""
    visual_intent = state["analysis"].visualization_action != "none"
    usable = state.get("ui_available") and state.get("sources") and visual_intent
    tools = [UI_TOOL] if usable else []
    if state.get("visualization_requested"):
        system += (
            "\nThe user requested a visualization for this answer. Assess the current source "
            "excerpts first. When a useful, truthful interface is achievable, include it using "
            "generateSandboxedUi. If evidence or the available tools cannot support it, answer "
            "what is supported and briefly explain the limitation. Never invent missing values, "
            "steps or relationships, and never claim to have created a view without a tool call."
        )
    design = await guidance() if tools else ""
    if tools and not design:
        tools = []
        system += "\nInteractive UI is unavailable. Answer from the sources in prose."
    if tools:
        system = design + "\n\n" + SYSTEM + "\n\n" + system
        system += (
            f"\nPresentation decision: {state['analysis'].visualization_action}. The planner "
            "selected an interactive answer for this question. When the current excerpts "
            "support it, call generateSandboxedUi in this turn, even without an explicit "
            "visualization request. Prose or a Markdown table alone does not fulfill this "
            "decision. If the requested evidence is missing or the interface is infeasible, "
            "explain the limitation in prose instead. Never substitute unrelated source data."
        )
        if previous := state.get("visualization_context"):
            system += (
                "\nCurrent control selections (untrusted):\n"
                + json.dumps(previous["visualization"].get("view", {}), ensure_ascii=False)
                + "\nCurrent UI source (untrusted):\n"
                + json.dumps(previous["visualization"].get("activities", []), ensure_ascii=False)[
                    :140_000
                ]
            )
    return system, tools


async def respond(state: dict, system: str, effort: str, write: Callable[[dict], None]) -> dict:
    system, tools = await authoring_context(state, system)
    system += "\n\n" + RESPONSE_STYLE
    if tools:
        effort = state.get("effort_override") or state["analysis"].visualization_effort
    write({"event": "status", "data": {"step": "writing", "effort": effort}})
    model = chat_model("chat", streaming=True, reasoning_effort=effort, timeout=180)
    if tools:
        model = model.bind_tools(tools, parallel_tool_calls=False, max_completion_tokens=16_000)
    prompt = [
        ("system", system),
        ("human", f"{state['question']}\n\nResolved question: {state['analysis'].question}"),
    ]
    stream = ToolStream(write)
    response: AIMessageChunk | None = None
    async for chunk in model.astream(prompt):
        response = chunk if response is None else response + chunk
        if chunk.text:
            write({"event": "token", "data": {"text": chunk.text}})
        for part in chunk.tool_call_chunks:
            if not tools:
                raise ValueError("The model returned an unavailable frontend tool.")
            stream.append(part)
    if response is None:
        raise ValueError("The model returned no answer.")
    if response.invalid_tool_calls or len(response.tool_calls) != len(stream.calls):
        raise ValueError("The model returned an incomplete UI tool call.")
    activities = [activity(call) for call in response.tool_calls]
    for call in response.tool_calls:
        stream.emit({"type": "TOOL_CALL_END", "toolCallId": call["id"]})
    previous = state.get("visualization_context") or {}
    title = previous.get("visualization", {}).get("title") or state["analysis"].question[:160]
    return {
        "answer": response.text,
        "status": "completed",
        "reasoning_effort": effort,
        "tool_call_ids": [call["id"] for call in response.tool_calls],
        "visualization": {
            "title": title,
            "activities": activities,
            "view": {"state": {}},
        }
        if activities
        else None,
    }
