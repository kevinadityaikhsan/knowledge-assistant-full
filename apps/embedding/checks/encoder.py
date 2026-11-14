"""Check serialized CPU work and caller cancellation without loading model weights."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import patch

import main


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
    with (
        ThreadPoolExecutor(max_workers=1) as encoder,
        patch.object(main, "encoder", encoder),
        patch.object(main, "model", SimpleNamespace(encode=encode)),
        patch.object(main, "pending", asyncio.Queue(maxsize=main.QUEUE_CAPACITY)),
    ):
        consumer = asyncio.create_task(main.encode_requests())
        try:
            first = asyncio.create_task(main.embed(request))
            assert await asyncio.to_thread(started.wait, 5)
            first.cancel()
            with suppress(asyncio.CancelledError):
                await first
            waiting = [asyncio.create_task(main.embed(request)) for _ in range(main.QUEUE_CAPACITY)]
            await asyncio.sleep(0)
            busy = await main.embed(request)
            assert busy.status_code == 503 and busy.headers["Retry-After"] == "1"
            assert (await main.health())["queued_requests"] == main.QUEUE_CAPACITY
            waiting[0].cancel()
            with suppress(asyncio.CancelledError):
                await waiting[0]
            assert calls == 1
            release.set()
            replies = await asyncio.gather(*waiting[1:])
            assert all(reply["vectors"] == [[1.0, 0.0]] for reply in replies)
            await main.pending.join()
            assert calls == main.QUEUE_CAPACITY and main.pending.empty()
            with patch.object(main.model, "encode", side_effect=RuntimeError("Encoding failed")):
                try:
                    await main.embed(request)
                except RuntimeError as error:
                    assert str(error) == "Encoding failed"
                else:
                    raise AssertionError("Encoding errors must reach the caller")
            assert (await main.embed(request))["vectors"] == [[1.0, 0.0]]
        finally:
            release.set()
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer
    assert maximum == 1
    assert main.EmbedRequest(type="query", inputs=["x" * 10_001]).inputs
    print("Encoder admission, cancellation, serialization and failure recovery pass.")


if __name__ == "__main__":
    asyncio.run(check())
