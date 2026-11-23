"""Server-Sent Events framing, and the heartbeat that keeps an answer stream open while it
waits for upstream work."""

import asyncio
import contextvars
import json
from collections.abc import AsyncIterator

import anyio

HEARTBEAT_SECONDS = 15
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}


def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def next_event[T](events: AsyncIterator[T]) -> T:
    """The next item, as a coroutine a task can run."""
    return await anext(events)


async def with_heartbeat(events: AsyncIterator[str]) -> AsyncIterator[str]:
    """SSE comments keep idle connections open while the answer waits for upstream work."""
    context = contextvars.copy_context()
    try:
        while True:
            pending = asyncio.create_task(next_event(events), context=context)
            try:
                while not (await asyncio.wait((pending,), timeout=HEARTBEAT_SECONDS))[0]:
                    yield ": keepalive\n\n"
                yield pending.result()
            except StopAsyncIteration:
                return
            finally:
                # A client that leaves cancels this wait on every loop turn; the shield keeps those
                # cancellations from reaching the answer while it saves.
                with anyio.CancelScope(shield=True):
                    pending.cancel()
                    await asyncio.gather(pending, return_exceptions=True)
    finally:
        # Closing the answer runs its cleanup, which the same cancellations would cut short.
        with anyio.CancelScope(shield=True):
            await events.aclose()
