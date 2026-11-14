"""AG-UI events for the owner-scoped answer and frontend-tool lifecycle."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from uuid import uuid4

from ag_ui.core import (
    ActivitySnapshotEvent,
    CustomEvent,
    RunErrorEvent,
    RunFinishedEvent,
    RunStartedEvent,
    TextMessageContentEvent,
    TextMessageEndEvent,
    TextMessageStartEvent,
    ToolCallArgsEvent,
    ToolCallEndEvent,
    ToolCallStartEvent,
)
from ag_ui.encoder import EventEncoder

PROTOCOL_EVENTS = {
    "ACTIVITY_SNAPSHOT": ActivitySnapshotEvent,
    "TOOL_CALL_START": ToolCallStartEvent,
    "TOOL_CALL_ARGS": ToolCallArgsEvent,
    "TOOL_CALL_END": ToolCallEndEvent,
}


async def events(source: AsyncIterator[dict], thread_id: str, run_id: str) -> AsyncIterator[str]:
    encoder = EventEncoder()
    message_id: str | None = None
    error = None
    async with aclosing(source):
        first = await anext(source, None)
        yield encoder.encode(RunStartedEvent(thread_id=thread_id, run_id=run_id))
        async for item in prepend(first, source):
            name, data = item["event"], item["data"]
            if name == "token":
                if message_id is None:
                    message_id = data.get("id") or str(uuid4())
                    yield encoder.encode(
                        TextMessageStartEvent(message_id=message_id, role="assistant")
                    )
                yield encoder.encode(
                    TextMessageContentEvent(message_id=message_id, delta=data["text"])
                )
            elif name == "protocol":
                if message_id is not None:
                    yield encoder.encode(TextMessageEndEvent(message_id=message_id))
                    message_id = None
                yield encoder.encode(PROTOCOL_EVENTS[data["type"]].model_validate(data))
            elif name == "error":
                error = data
            elif name == "done":
                if message_id is not None:
                    yield encoder.encode(TextMessageEndEvent(message_id=message_id))
                yield encoder.encode(CustomEvent(name="done", value=data))
                if error:
                    yield encoder.encode(RunErrorEvent(**error))
                else:
                    yield encoder.encode(
                        RunFinishedEvent(thread_id=thread_id, run_id=run_id, result=data)
                    )
            else:
                yield encoder.encode(CustomEvent(name=name, value=data))


async def prepend(first: dict | None, source: AsyncIterator[dict]) -> AsyncIterator[dict]:
    if first is not None:
        yield first
    async for item in source:
        yield item
