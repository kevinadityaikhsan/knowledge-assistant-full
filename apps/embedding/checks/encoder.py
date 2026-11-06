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
        assert options == {"normalize_embeddings": True, "batch_size": 8}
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
    ):
        first = asyncio.create_task(main.embed(request))
        assert await asyncio.to_thread(started.wait, 5)
        first.cancel()
        with suppress(asyncio.CancelledError):
            await first
        second = asyncio.create_task(main.embed(request))
        try:
            await asyncio.sleep(0.05)
            assert calls == 1
        finally:
            release.set()
        assert (await second)["vectors"] == [[1.0, 0.0]]
        await asyncio.gather(*(main.embed(request) for _ in range(4)))
    assert maximum == 1 and calls == 6
    print("CPU encoding stays serialized after caller cancellation and concurrent requests.")


if __name__ == "__main__":
    asyncio.run(check())
