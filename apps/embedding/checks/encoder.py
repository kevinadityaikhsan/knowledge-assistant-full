"""Check batching, question priority, admission and disconnection without loading model weights."""

import asyncio
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from types import SimpleNamespace
from unittest.mock import patch

from pydantic import ValidationError

import main

LONG = " ".join(["word"] * 600)


class Caller:
    """A connection that stays open until the caller leaves."""

    def __init__(self) -> None:
        self.gone = asyncio.Event()

    async def receive(self) -> dict:
        await self.gone.wait()
        return {"type": "http.disconnect"}


class Model:
    """Counts a word as a token and records each encode, holding the first until released."""

    def __init__(self) -> None:
        self.batches: list[list[str]] = []
        self.started, self.release = threading.Event(), threading.Event()
        self.active = self.maximum = 0
        self.lock = threading.Lock()
        self.fail = False

    def tokenizer(self, texts: list[str]) -> dict:
        return {"input_ids": [text.split() for text in texts]}

    def encode(self, texts: list[str], **options: object) -> SimpleNamespace:
        assert options == {"normalize_embeddings": True, "batch_size": len(texts)}
        with self.lock:
            self.batches.append(texts)
            self.active += 1
            self.maximum = max(self.maximum, self.active)
            first = len(self.batches) == 1
        if first:
            self.started.set()
            assert self.release.wait(5)
        with self.lock:
            self.active -= 1
        if self.fail:
            raise RuntimeError("Failed")
        return SimpleNamespace(tolist=lambda: [[1.0, 0.0] for _ in texts])


def check_batches() -> None:
    model = Model()
    model.release.set()
    with patch.object(main, "model", model):
        short = [f"title: none | text: fact {n}" for n in range(40)]
        assert main.batch_size(short) == main.BATCH_TEXTS
        assert main.batch_size([LONG, LONG]) == 1
        # A long text after short ones closes the batch before it.
        assert main.batch_size(["a b c", "d e f", LONG]) == 2


async def check() -> None:
    check_batches()
    model = Model()
    query = main.EmbedRequest(type="query", inputs=["Manager"])
    passages = main.EmbedRequest(type="document", inputs=[LONG, LONG + " two", LONG + " three"])
    with (
        ThreadPoolExecutor(max_workers=1) as encoder,
        patch.object(main, "encoder", encoder),
        patch.object(main, "model", model),
        patch.object(main, "pending", asyncio.PriorityQueue()),
        patch.object(main, "admitted", 0),
    ):
        consumer = asyncio.create_task(main.encode_requests())
        try:
            with patch.object(main, "consumer", consumer):
                indexing = asyncio.create_task(main.embed(passages, Caller()))
                assert await asyncio.to_thread(model.started.wait, 5)
                # A question asked during indexing is encoded after the current batch.
                asking = asyncio.create_task(main.embed(query, Caller()))
                await asyncio.sleep(0)
                model.release.set()
                assert (await asking)["vectors"] == [[1.0, 0.0]]
                assert len((await indexing)["vectors"]) == 3
                assert model.batches[1] == [main.QUERY_PROMPT + "Manager"]
                assert len(model.batches) == 4
                assert main.admitted == 0

                model.batches.clear()
                model.started.clear()
                model.release.clear()
                leaving = Caller()
                departed = asyncio.create_task(main.embed(passages, leaving))
                assert await asyncio.to_thread(model.started.wait, 5)
                callers = [Caller() for _ in range(main.QUEUE_CAPACITY - 1)]
                waiting = [asyncio.create_task(main.embed(query, c)) for c in callers]
                await asyncio.sleep(0)
                busy = await main.embed(query, Caller())
                assert busy.status_code == 503 and busy.headers["Retry-After"] == "1"
                assert (await main.health())["queued_requests"] == main.QUEUE_CAPACITY
                leaving.gone.set()
                assert (await departed).status_code == 503
                # The place a departed caller held admits a new caller at once.
                joined = asyncio.create_task(main.embed(query, Caller()))
                await asyncio.sleep(0)
                assert main.admitted == main.QUEUE_CAPACITY
                model.release.set()
                replies = await asyncio.gather(*waiting, joined)
                assert all(reply["vectors"] == [[1.0, 0.0]] for reply in replies)
                await main.pending.join()
                # The departed request stopped after its first batch.
                assert sum(LONG in batch[0] for batch in model.batches) == 1
                assert main.admitted == 0

                model.fail = True
                try:
                    await main.embed(query, Caller())
                except RuntimeError as failure:
                    assert str(failure) == "Failed"
                else:
                    raise AssertionError("Encoding errors must reach the caller")
                model.fail = False
                assert (await main.embed(query, Caller()))["vectors"] == [[1.0, 0.0]]
        finally:
            model.release.set()
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer
        assert (await main.health()).status_code == 503
    assert model.maximum == 1
    assert main.EmbedRequest(type="query", inputs=["x" * 10_001]).inputs
    try:
        main.EmbedRequest(type="query", inputs=["x" * 32_001])
    except ValidationError:
        pass
    else:
        raise AssertionError("Oversized inputs must be refused")
    print("Encoder batching, question priority, admission, disconnection and recovery pass.")


if __name__ == "__main__":
    asyncio.run(check())
