"""Stream model text and visual tool calls in conversational order."""

import json
import logging
from collections.abc import Callable
from uuid import uuid4

import httpx
import openai
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    HumanMessage,
    SystemMessage,
    ToolMessage,
)

from knowledge_assistant.chat.analysis import DRAWN
from knowledge_assistant.chat.prompts import RESPONSE_STYLE
from knowledge_assistant.clients.llm import chat_model, is_budget_error
from knowledge_assistant.visualizations import dashboard, figures, matrix
from knowledge_assistant.visualizations.apps import SYSTEM, guidance
from knowledge_assistant.visualizations.capabilities import (
    ADJUST,
    BAR,
    DASHBOARD,
    LINE,
    MATRIX,
    SANDBOX,
    TABLE,
    Capability,
    dashboard_eligible,
    figures_eligible,
    line_eligible,
    matrix_eligible,
    selected_figure,
    table_eligible,
)
from knowledge_assistant.visualizations.generate import activity

logger = logging.getLogger(__name__)

MAX_CALLS = 3
# The rule every visual tool shares, so the answer's text and its visual agree.
VISUAL_RULE = (
    "State the takeaway and its caveats in prose before a visual tool's call and leave the values "
    "it shows to it. When the prose refers to a figure, table or view, make that call in this "
    "answer."
)
# The output a correction turn may spend, which one figure call's arguments fit within.
CORRECTION_TOKENS = 2_000
MISSING = """## Drawing the figure the answer describes
The task's answer_without_figure is this answer's text, written without a figure call. When it
refers to a figure or table, or leaves out values it says a figure shows, call the figure tool that
shows them from the sources. When the sources cannot support a figure, make no call. The answer's
text is already written, so write none."""
CORRECTION = """## Correcting a figure
A figure tool's result can say the figure was not drawn and why, with the source's columns. Call
a figure tool once more with arguments the source supports, or make no call when it cannot
support the figure. The answer's text is already written, so write none."""
TOO_LONG = "The figure request was too long to draw."


class ToolStream:
    """The answer's visual calls as they arrive, of which the first to start is its visual."""

    def __init__(self, write: Callable[[dict], None], offered: list[Capability]) -> None:
        self.write = write
        self.offered = {capability.tool["name"]: capability for capability in offered}
        self.calls: dict[int, dict] = {}
        self.message_id = str(uuid4())

    def emit(self, event: dict) -> None:
        self.write({"event": "protocol", "data": event})

    def append(self, part: dict) -> None:
        index = part.get("index") or 0
        if index not in self.calls:
            self._start(index, part)
        call = self.calls[index]
        if args := part.get("args"):
            call["size"] += len(args)
            if call["size"] > call["max_chars"]:
                # A figure call too long to draw is refused, and a streaming interface fails.
                if call["delivery"] == "stream":
                    raise ValueError("The visual tool call exceeds its size limit.")
                call["too_long"] = True
            if call["delivery"] == "stream" and not call["dropped"]:
                self.emit({"type": "TOOL_CALL_ARGS", "toolCallId": call["id"], "delta": args})

    def _start(self, index: int, part: dict) -> None:
        name = part.get("name")
        if len(self.calls) >= MAX_CALLS or name not in self.offered or not part.get("id"):
            raise ValueError("The model returned an unsupported frontend tool call.")
        capability = self.offered[name]
        # A call after the answer's visual never reaches the browser.
        dropped = any(not call["dropped"] for call in self.calls.values())
        call = {
            "id": part["id"],
            "delivery": capability.delivery,
            "size": 0,
            "max_chars": capability.max_chars,
            "too_long": False,
            "dropped": dropped,
            "activity_id": f"{part['id']}-activity",
            "kind": capability.kind,
        }
        self.calls[index] = call
        if dropped:
            logger.warning("A second visual call was dropped: %s", name)
        elif capability.delivery == "stream":
            self.emit(
                {
                    "type": "TOOL_CALL_START",
                    "toolCallId": part["id"],
                    "toolCallName": name,
                    "parentMessageId": self.message_id,
                }
            )
        else:
            self.emit(
                {
                    "type": "ACTIVITY_SNAPSHOT",
                    "messageId": call["activity_id"],
                    "activityType": capability.activity_type,
                    "content": figures.pending(capability.kind),
                }
            )


def _composite_interface(state: dict) -> bool:
    """Whether multi-result high-effort runs belong in a dashboard rather than one chart."""
    analysis = state["analysis"]
    results = state.get("query_results") or {}
    if getattr(analysis, "visualization_effort", None) != "high" or len(results) < 2:
        return False
    if analysis.visualization_action == "create":
        return True
    previous = (state.get("visualization_context") or {}).get("visualization", {})
    return any(
        item.get("content", {}).get("kind") == "dashboard"
        for item in previous.get("activities", [])
    )


async def _offered(state: dict) -> tuple[list[Capability], str]:
    """The visual tools the run offers, at most three, and the sandbox's design reference."""
    action = state["analysis"].visualization_action
    if action == "none":
        return [], ""
    if action == "table":
        # A table answer lists rows or compares clauses natively, with no interface to author.
        return [
            capability
            for capability, eligible in ((TABLE, table_eligible), (MATRIX, matrix_eligible))
            if eligible(state)
        ], ""
    if selected_figure(state):
        # A presentation edit of a figure keeps it a figure drawn from what it already holds.
        return [ADJUST], ""
    offered, design = [], ""
    if state.get("ui_available") and state.get("sources"):
        design = await guidance()
        if design:
            offered.append(SANDBOX)
    # High-effort workbook runs compose a server-bound dashboard or sandboxed interface.
    if _composite_interface(state):
        if dashboard_eligible(state):
            offered.append(DASHBOARD)
    elif figures_eligible(state):
        listed = [TABLE] if table_eligible(state) else []
        offered += [BAR, LINE] if line_eligible(state) else [BAR, *listed]
    elif not state.get("query_results") and matrix_eligible(state):
        offered.append(MATRIX)
    return offered, design


async def authoring_context(state: dict, system: str) -> tuple[str, list[Capability]]:
    """The system prompt and the visual tools this run can use."""
    action = state["analysis"].visualization_action
    offered, design = await _offered(state)
    if SANDBOX in offered:
        system = SYSTEM + "\n\n## Design reference\n" + design + "\n\n" + system
    for capability in (BAR, LINE, TABLE, MATRIX, DASHBOARD, ADJUST):
        if capability in offered:
            system += "\n\n" + capability.guidance
    if offered:
        system += f"\n## Presentation task\nRequested action: {action}.\n{VISUAL_RULE}"
    elif state.get("ui_available") and state.get("sources") and action in DRAWN:
        system += "\nInteractive UI is unavailable. Answer from the sources in prose."
    elif state.get("visualization_requested"):
        system += (
            "\nThe user requested a visual answer. Assess the current source excerpts first. "
            "Answer what the evidence supports and explain why a visual cannot be provided "
            "with the available sources and tools."
        )
    return system, offered


def _answer_context(state: dict, context: dict | None, include_visual: bool) -> dict:
    task = {
        **(context or {}),
        "question": state["question"],
        "resolved_question": state["analysis"].question,
    }
    if previous := state.get("visualization_context"):
        # Every answer sees the view's settings, and only one that can edit it sees its source.
        task["selected_visual"] = {"controls": previous["visualization"].get("view", {})}
        if include_visual:
            task["selected_visual"]["source"] = json.dumps(
                previous["visualization"].get("activities", []), ensure_ascii=False
            )[:140_000]
    return task


def _adjusted(call: dict, state: dict) -> dict:
    """The selected figure changed as the call asks, citing its source by this run's number."""
    selected = selected_figure(state)
    if selected is None:
        raise figures.FigureRefused("No figure is selected to change.")
    content = figures.adjust(call["args"], selected["content"])
    # The view's reused sources keep the numbers they were saved with, in a new order.
    saved = content["source"]["n"]
    numbers = [
        n for n, source in enumerate(state.get("sources", []), 1) if source.get("n") == saved
    ]
    if not numbers:
        raise figures.FigureRefused("The figure's source is no longer available.")
    content["source"]["n"] = numbers[0]
    return content


def _figure(call: dict, activity_id: str, state: dict, kind: str) -> dict:
    """The figure activity for a call, ready or refused with its reason."""
    try:
        if call["name"] == ADJUST.tool["name"]:
            content = _adjusted(call, state)
        elif call["name"] == LINE.tool["name"]:
            content = figures.line(
                call["args"], state.get("sources", []), state.get("query_results", {})
            )
        elif call["name"] == TABLE.tool["name"]:
            content = figures.table(
                call["args"], state.get("sources", []), state.get("query_results", {})
            )
        elif call["name"] == MATRIX.tool["name"]:
            content = matrix.materialize(call["args"], state.get("sources", []))
        elif call["name"] == DASHBOARD.tool["name"]:
            content = dashboard.materialize(
                call["args"], state.get("sources", []), state.get("query_results", {})
            )
        else:
            content = figures.bar(
                call["args"], state.get("sources", []), state.get("query_results", {})
            )
    except figures.FigureRefused as reason:
        content = figures.refused(str(reason), kind)
    return _activity(activity_id, content)


def _activity(activity_id: str, content: dict) -> dict:
    return {
        "id": activity_id,
        "role": "activity",
        "activityType": figures.FIGURE_TYPE,
        "content": content,
    }


def _activities(stream: ToolStream, calls: list[dict], state: dict) -> tuple[list, list[str]]:
    """The answer's visual activity and the browser tool calls the client acknowledges."""
    by_id = {call["id"]: call for call in calls}
    activities, acknowledged = [], []
    for started in stream.calls.values():
        if started["dropped"]:
            continue
        call = by_id[started["id"]]
        if started["delivery"] == "stream":
            activities.append(activity(call))
            stream.emit({"type": "TOOL_CALL_END", "toolCallId": call["id"]})
            acknowledged.append(call["id"])
        elif started["too_long"]:
            activities.append(
                _activity(started["activity_id"], figures.refused(TOO_LONG, started["kind"]))
            )
        else:
            activities.append(_figure(call, started["activity_id"], state, started["kind"]))
    return activities, acknowledged


def _figure_tools(offered: list[Capability]) -> dict[str, Capability]:
    return {c.tool["name"]: c for c in offered if c.delivery == "snapshot"}


async def _figure_turn(messages: list, tools: dict[str, Capability]) -> dict | None:
    """One low-effort figure call on a follow-up turn, or None when none is made."""
    # Naming arguments needs little reasoning, which the small output limit also counts.
    model = chat_model("chat", reasoning_effort="low", timeout=120).bind_tools(
        [capability.tool for capability in tools.values()],
        parallel_tool_calls=False,
        max_completion_tokens=CORRECTION_TOKENS,
    )
    try:
        reply = await model.ainvoke(messages)
    except (openai.OpenAIError, httpx.HTTPError, TimeoutError, ValueError) as error:
        if is_budget_error(error):
            raise
        logger.warning("A figure follow-up turn failed", exc_info=True)
        return None
    return next((c for c in reply.tool_calls if c["name"] in tools), None)


async def _drawn(
    activities: list[dict],
    response: AIMessageChunk,
    prompt: list[tuple[str, str]],
    offered: list[Capability],
    state: dict,
    stream: ToolStream,
) -> list[dict]:
    """The answer's figure when it drew no visual, from one follow-up turn with figure tools."""
    tools = _figure_tools(offered)
    if activities or response.tool_calls or not tools or state.get("evidence_supported") is False:
        return activities
    task = {**json.loads(prompt[1][1]), "answer_without_figure": response.text}
    messages = [
        SystemMessage(prompt[0][1] + "\n\n" + MISSING),
        HumanMessage(json.dumps(task, ensure_ascii=False)),
    ]
    call = await _figure_turn(messages, tools)
    if call is None:
        return activities
    capability = tools[call["name"]]
    activity_id = f"{call.get('id') or uuid4().hex}-activity"
    built = _figure(call, activity_id, state, capability.kind)
    # A recovered call the evidence cannot support is dropped so prose stays clean.
    if built["content"]["status"] != "ready":
        return activities
    # The figure's placeholder follows the prose already streamed.
    stream.emit(
        {
            "type": "ACTIVITY_SNAPSHOT",
            "messageId": activity_id,
            "activityType": capability.activity_type,
            "content": figures.pending(capability.kind),
        }
    )
    return [built]


async def _corrected(
    activities: list[dict],
    calls: list[dict],
    prompt: list[tuple[str, str]],
    offered: list[Capability],
    state: dict,
) -> list[dict]:
    """The activities with a refused figure redrawn by one corrected call the model makes."""
    tools = _figure_tools(offered)
    refused = next(
        (
            item
            for item in activities
            if item["activityType"] == figures.FIGURE_TYPE
            and item["content"]["status"] == "refused"
        ),
        None,
    )
    call = next((c for c in calls if refused and f"{c['id']}-activity" == refused["id"]), None)
    if not tools or refused is None or call is None:
        return activities
    sources, results = state.get("sources", []), state.get("query_results", {})
    note = refused["content"]["note"] + figures.result_columns(call["args"], sources, results)
    messages = [
        SystemMessage(prompt[0][1] + "\n\n" + CORRECTION),
        HumanMessage(prompt[1][1]),
        AIMessage(content="", tool_calls=[call]),
        ToolMessage(f"The figure was not drawn. {note}", tool_call_id=call["id"]),
    ]
    fixed = await _figure_turn(messages, tools)
    if fixed is None:
        return activities
    redrawn = _figure(fixed, refused["id"], state, tools[fixed["name"]].kind)
    return [redrawn if item is refused else item for item in activities]


async def respond(
    state: dict,
    system: str,
    effort: str,
    write: Callable[[dict], None],
    context: dict | None = None,
) -> dict:
    system, offered = await authoring_context(state, system)
    system += "\n\n" + RESPONSE_STYLE
    # Authoring an interface takes the visual effort, unless a native figure or dashboard fits.
    if DASHBOARD in offered:
        effort = state.get("effort_override") or "medium"
    elif SANDBOX in offered and BAR not in offered:
        effort = state.get("effort_override") or state["analysis"].visualization_effort
    write({"event": "status", "data": {"step": "writing", "effort": effort}})
    model = chat_model("chat", streaming=True, reasoning_effort=effort, timeout=180)
    if offered:
        model = model.bind_tools(
            [capability.tool for capability in offered],
            parallel_tool_calls=False,
            max_completion_tokens=16_000,
        )
    task = _answer_context(state, context, bool(offered))
    prompt = [("system", system), ("human", json.dumps(task, ensure_ascii=False))]
    stream = ToolStream(write, offered)
    response: AIMessageChunk | None = None
    async for chunk in model.astream(prompt):
        response = chunk if response is None else response + chunk
        if chunk.text:
            write({"event": "token", "data": {"text": chunk.text}})
        for part in chunk.tool_call_chunks:
            if not offered:
                raise ValueError("The model returned an unavailable frontend tool.")
            stream.append(part)
    if response is None:
        raise ValueError("The model returned no answer.")
    if response.invalid_tool_calls or len(response.tool_calls) != len(stream.calls):
        raise ValueError("The model returned an incomplete UI tool call.")
    activities, acknowledged = _activities(stream, response.tool_calls, state)
    activities = await _corrected(activities, response.tool_calls, prompt, offered, state)
    activities = await _drawn(activities, response, prompt, offered, state, stream)
    previous = state.get("visualization_context") or {}
    built = [
        item["content"].get("title")
        for item in activities
        if item["activityType"] == figures.FIGURE_TYPE
    ]
    # An edit drawing new evidence takes its new figure's title, and other edits keep the view's.
    kept = None if getattr(state["analysis"], "visualization_data_change", False) else previous
    title = (
        (kept or {}).get("visualization", {}).get("title")
        or next(filter(None, built), None)
        or state["analysis"].question[:160]
    )
    return {
        "answer": response.text,
        "status": "completed",
        "reasoning_effort": effort,
        "tool_call_ids": acknowledged,
        "visualization": {
            "title": title,
            "activities": activities,
            "view": {"state": {}},
        }
        if activities
        else None,
    }
