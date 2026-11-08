"""Query vectors are cached by text, least recently used out first; documents never are."""

import asyncio
import json
from collections import OrderedDict

import httpx
import pytest

from knowledge_assistant.clients import embedding


@pytest.fixture
def requests(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    sent: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        sent.append(body)
        return httpx.Response(
            200, json={"vectors": [[float(len(text)), 0.5] for text in body["inputs"]]}
        )

    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://embedding", transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    return sent


async def test_a_repeated_query_skips_the_service(requests: list[dict]) -> None:
    first = await embedding.embed("query", ["petty cash", "claims"])
    again = await embedding.embed("query", ["claims", "petty cash", "advance"])
    assert first == [[10.0, 0.5], [6.0, 0.5]]
    assert again == [[6.0, 0.5], [10.0, 0.5], [7.0, 0.5]]
    assert [body["inputs"] for body in requests] == [["petty cash", "claims"], ["advance"]]
    assert await embedding.embed_query("claims") == [6.0, 0.5] and len(requests) == 2


async def test_documents_and_titled_inputs_always_reach_the_service(requests: list[dict]) -> None:
    for _ in range(2):
        await embedding.embed("document", ["Claims are paid monthly."], ["Policy"])
        await embedding.embed("query", ["claims"], ["Policy"])
    assert len(requests) == 4 and not embedding._queries


async def test_the_least_recently_used_query_leaves_first(
    requests: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embedding, "QUERY_CACHE_SIZE", 2)
    await embedding.embed("query", ["a", "b"])
    await embedding.embed("query", ["a"])
    await embedding.embed("query", ["c", "c"])
    assert list(embedding._queries) == ["a", "c"]
    assert await embedding.embed("query", ["b", "c"]) == [[1.0, 0.5], [1.0, 0.5]]
    assert [body["inputs"] for body in requests] == [["a", "b"], ["c"], ["b"]]


async def test_a_pending_request_retains_hits_evicted_by_an_earlier_request(
    requests: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embedding, "QUERY_CACHE_SIZE", 2)
    cached = (await embedding.embed("query", ["common", "recent"]))[0]
    first_started, second_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def vectors(
        kind: str, inputs: list[str], titles: list[str] | None = None
    ) -> list[list[float]]:
        if inputs == ["earlier"]:
            first_started.set()
            await release.wait()
        else:
            assert inputs == ["question"]
            second_started.set()
            await first
        return [[99.0] for _ in inputs]

    monkeypatch.setattr(embedding, "_vectors", vectors)
    first = asyncio.create_task(embedding.embed("query", ["earlier"]))
    await first_started.wait()
    second = asyncio.create_task(embedding.embed("query", ["question", "common"]))
    await second_started.wait()
    release.set()
    await first
    assert await second == [[99.0], cached]
    assert len(embedding._queries) == 2
