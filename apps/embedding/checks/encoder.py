"""Check serialized CPU work and caller disconnection without loading model weights."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

import main


class Caller:
    """A connection that stays open until the caller leaves."""

    def __init__(self) -> None:
        self.gone = asyncio.Event()

    async def receive(self) -> dict:
        await self.gone.wait()
        return {"type": "http.disconnect"}


async def check() -> None:
    started, release = threading.Event(), threading.Event()
    active = maximum = calls = 0
    lock = threading.Lock()

    def encode(texts: list[str], **options: object) -> SimpleNamespace:
        nonlocal active, maximum, calls
        assert options == {"normalize_embeddings": True, "batch_size": 1}
        with lock:
            calls += 1
            active += 1
            maximum = max(maximum, active)
            first = calls == 1
        if first:
            started.set()
            assert release.wait(5)
        with lock:
            active -= 1
        return SimpleNamespace(tolist=lambda: [[1.0, 0.0] for _ in texts])

    request = main.EmbedRequest(type="query", inputs=["Manager"])
    two = main.EmbedRequest(type="document", inputs=["First", "Second"])
    with (
        ThreadPoolExecutor(max_workers=1) as encoder,
        patch.object(main, "encoder", encoder),
        patch.object(main, "model", SimpleNamespace(encode=encode)),
        patch.object(main, "pending", asyncio.Queue()),
        patch.object(main, "admitted", 0),
    ):
        consumer = asyncio.create_task(main.encode_requests())
        try:
            with patch.object(main, "consumer", consumer):
                leaving = Caller()
                first = asyncio.create_task(main.embed(two, leaving))
                assert await asyncio.to_thread(started.wait, 5)
                leaving.gone.set()
                assert (await first).status_code == 503 and main.admitted == 0
                callers = [Caller() for _ in range(main.QUEUE_CAPACITY)]
                waiting = [asyncio.create_task(main.embed(request, c)) for c in callers]
                await asyncio.sleep(0)
                busy = await main.embed(request, Caller())
                assert busy.status_code == 503 and busy.headers["Retry-After"] == "1"
                assert (await main.health())["queued_requests"] == main.QUEUE_CAPACITY
                callers[0].gone.set()
                await waiting[0]
                # The place a departed caller held admits a new caller at once.
                joined = asyncio.create_task(main.embed(request, Caller()))
                await asyncio.sleep(0)
                assert main.admitted == main.QUEUE_CAPACITY and calls == 1
                release.set()
                replies = await asyncio.gather(*waiting[1:], joined)
                assert all(reply["vectors"] == [[1.0, 0.0]] for reply in replies)
                await main.pending.join()
                # The departed two-text request stopped after its first text.
                assert calls == main.QUEUE_CAPACITY + 1 and main.admitted == 0
                with patch.object(main.model, "encode", side_effect=RuntimeError("Failed")):
                    try:
                        await main.embed(request, Caller())
                    except RuntimeError as failure:
                        assert str(failure) == "Failed"
                    else:
                        raise AssertionError("Encoding errors must reach the caller")
                assert (await main.embed(request, Caller()))["vectors"] == [[1.0, 0.0]]
        finally:
            release.set()
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer
        assert (await main.health()).status_code == 503
    assert maximum == 1
    assert main.EmbedRequest(type="query", inputs=["x" * 10_001]).inputs
    try:
        main.EmbedRequest(type="query", inputs=["x" * 32_001])
    except ValidationError:
        pass
    else:
        raise AssertionError("Oversized inputs must be refused")
    print("Encoder admission, disconnection, serialization and failure recovery pass.")


if __name__ == "__main__":
    asyncio.run(check())
