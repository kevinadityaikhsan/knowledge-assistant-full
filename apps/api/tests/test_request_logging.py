import re

import pytest
from starlette.types import Message, Receive, Scope, Send

from knowledge_assistant.shared.logging import RequestIdMiddleware, request_id


@pytest.mark.parametrize(
    "incoming,accepted",
    [
        (b"trace.123:abc-XYZ_09", True),
        (b"\xff", False),
        (b"x" * 65, False),
        (b"bad\r\nHeader: value", False),
        (b"", False),
    ],
)
async def test_request_ids_are_bounded_header_safe_and_context_scoped(
    incoming: bytes,
    accepted: bool,
) -> None:
    sent = []
    seen = []

    async def app(scope: Scope, receive: Receive, send: Send) -> None:
        seen.append(request_id.get())
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def receive() -> Message:
        return {"type": "http.request", "body": b""}

    async def send(message: Message) -> None:
        sent.append(message)

    previous = request_id.get()
    await RequestIdMiddleware(app)(
        {"type": "http", "headers": [(b"x-request-id", incoming)]}, receive, send
    )
    outgoing = dict(sent[0]["headers"])[b"x-request-id"]
    assert outgoing == seen[0].encode()
    if accepted:
        assert outgoing == incoming
    else:
        assert re.fullmatch(rb"[0-9a-f]{32}", outgoing)
    assert request_id.get() == previous
