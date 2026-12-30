import asyncio
import threading
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from botocore.exceptions import ClientError
from starlette.requests import ClientDisconnect

from knowledge_assistant.clients import storage
from knowledge_assistant.documents.router import DocumentFileResponse


@pytest.mark.parametrize("mode", ["complete", "read_error", "disconnect", "cancel"])
@pytest.mark.parametrize("original", [False, True])
async def test_pdf_stream_is_bounded_and_closes_on_every_exit(
    monkeypatch: pytest.MonkeyPatch, mode: str, original: bool
) -> None:
    reads: list[int] = []
    closes = []
    closed = threading.Event()
    remaining = 3 * 1024 * 1024

    def read(size: int) -> bytes:
        nonlocal remaining
        reads.append(size)
        if mode == "read_error" and len(reads) == 2:
            raise RuntimeError("Storage failed")
        length = min(size, remaining)
        remaining -= length
        return b"x" * length

    def close() -> None:
        closes.append(True)
        closed.set()

    body = SimpleNamespace(read=read, close=close)
    monkeypatch.setattr(
        storage,
        "s3",
        SimpleNamespace(get_object=lambda **_: {"Body": body, "ContentLength": remaining}),
    )
    sent, first_chunk = [], asyncio.Event()

    async def send(message: dict) -> None:
        sent.append(message)
        if message["type"] == "http.response.body" and message.get("body"):
            first_chunk.set()
            if mode == "disconnect":
                raise OSError("Disconnected")
            if mode == "cancel":
                await asyncio.Future()

    kind, media = ("source", "application/octet-stream") if original else ("pdf", "application/pdf")
    response = DocumentFileResponse(
        "document", {"Cache-Control": "private, max-age=300"}, kind, media
    )
    task = asyncio.create_task(
        response({"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    )
    await asyncio.wait_for(first_chunk.wait(), 2)
    assert reads[0] == 1024 * 1024
    if mode == "cancel":
        task.cancel()
    if mode != "complete":
        expected = {
            "read_error": RuntimeError,
            "disconnect": ClientDisconnect,
            "cancel": asyncio.CancelledError,
        }[mode]
        with pytest.raises(expected):
            await task
    else:
        await task
        assert remaining == 0 and len(reads) == 4
        headers = dict(sent[0]["headers"])
        assert headers[b"content-length"] == b"3145728"
        assert headers[b"content-type"] == (
            b"application/octet-stream" if original else b"application/pdf"
        )
    assert await asyncio.to_thread(closed.wait, 2)
    assert closes == [True]


async def test_cancelled_pdf_acquisition_closes_the_late_body(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    started, release, closed = threading.Event(), threading.Event(), threading.Event()
    closes = []

    def close() -> None:
        closes.append(True)
        closed.set()

    def get_object(**kwargs: object) -> dict:
        started.set()
        assert release.wait(3)
        return {"Body": SimpleNamespace(close=close), "ContentLength": 0}

    monkeypatch.setattr(storage, "s3", SimpleNamespace(get_object=get_object))
    response = DocumentFileResponse("document", {}, "pdf", "application/pdf")
    task = asyncio.create_task(
        response({"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), AsyncMock())
    )
    assert await asyncio.to_thread(started.wait, 2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    release.set()
    assert await asyncio.to_thread(closed.wait, 2)
    assert closes == [True]


async def test_a_file_removed_since_its_link_was_issued_is_gone(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def missing(**_: object) -> None:
        raise ClientError({"Error": {"Code": "NoSuchKey", "Message": "gone"}}, "GetObject")

    monkeypatch.setattr(storage, "s3", SimpleNamespace(get_object=missing))
    sent: list[dict] = []

    async def send(message: dict) -> None:
        sent.append(message)

    response = DocumentFileResponse("document", {}, "pdf", "application/pdf")
    await response({"type": "http", "asgi": {"spec_version": "2.4"}}, AsyncMock(), send)
    assert sent[0]["status"] == 410
    assert b"FILE_UNAVAILABLE" in sent[1]["body"]
