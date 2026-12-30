"""Query vectors are cached by text, least recently used out first, unlike documents."""

import asyncio
import json
from collections import OrderedDict
from contextlib import suppress
from unittest.mock import AsyncMock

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
            200,
            json={"vectors": [[float(len(t)), 0.5] for t in body["inputs"]], "model": "gemma@1"},
        )

    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://embedding", transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    return sent


async def test_a_repeated_query_skips_the_service(requests: list[dict]) -> None:
    first, _ = await embedding.embed_queries(["petty cash", "claims"])
    again, model = await embedding.embed_queries(["claims", "petty cash", "advance"])
    assert first == [[10.0, 0.5], [6.0, 0.5]]
    assert again == [[6.0, 0.5], [10.0, 0.5], [7.0, 0.5]]
    assert [body["inputs"] for body in requests] == [["petty cash", "claims"], ["advance"]]
    assert await embedding.embed_query("claims") == ([6.0, 0.5], model) and len(requests) == 2


async def test_documents_always_reach_the_service_and_name_its_model(requests: list[dict]) -> None:
    for _ in range(2):
        found = await embedding.embed_documents(["Claims are paid monthly."], ["Policy"])
        assert found == ([[24.0, 0.5]], "gemma@1")
    assert len(requests) == 2 and not embedding._queries


async def test_the_least_recently_used_query_leaves_first(
    requests: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embedding, "QUERY_CACHE_SIZE", 2)
    await embedding.embed_queries(["a", "b"])
    await embedding.embed_queries(["a"])
    await embedding.embed_queries(["c", "c"])
    assert list(embedding._queries) == ["a", "c"]
    assert (await embedding.embed_queries(["b", "c"]))[0] == [[1.0, 0.5], [1.0, 0.5]]
    assert [body["inputs"] for body in requests] == [["a", "b"], ["c"], ["b"]]


async def test_a_pending_request_retains_hits_evicted_by_an_earlier_request(
    requests: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(embedding, "QUERY_CACHE_SIZE", 2)
    cached = (await embedding.embed_queries(["common", "recent"]))[0][0]
    first_started, second_started, release = asyncio.Event(), asyncio.Event(), asyncio.Event()

    async def vectors(
        kind: str, inputs: list[str], titles: list[str] | None = None
    ) -> tuple[list[list[float]], str]:
        if inputs == ["earlier"]:
            first_started.set()
            await release.wait()
        else:
            assert inputs == ["question"]
            second_started.set()
            await first
        return [[99.0] for _ in inputs], "gemma@1"

    monkeypatch.setattr(embedding, "_vectors", vectors)
    first = asyncio.create_task(embedding.embed_queries(["earlier"]))
    await first_started.wait()
    second = asyncio.create_task(embedding.embed_queries(["question", "common"]))
    await second_started.wait()
    release.set()
    await first
    assert (await second)[0] == [[99.0], cached]
    assert len(embedding._queries) == 2


@pytest.mark.parametrize("failure", [False, True])
async def test_concurrent_misses_share_work_and_recover_from_failure(
    monkeypatch: pytest.MonkeyPatch, failure: bool
) -> None:
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    started, release = asyncio.Event(), asyncio.Event()

    async def vectors(
        kind: str, inputs: list[str], titles: list[str] | None = None
    ) -> tuple[list[list[float]], str]:
        started.set()
        await release.wait()
        if failure:
            raise RuntimeError("Encoder unavailable")
        return [[float(len(text))] for text in inputs], "gemma@1"

    call = AsyncMock(side_effect=vectors)
    monkeypatch.setattr(embedding, "_vectors", call)
    first = asyncio.create_task(embedding.embed_queries(["claims", "policy"]))
    await started.wait()
    second = asyncio.create_task(embedding.embed_queries(["policy", "new"]))
    await asyncio.sleep(0)
    assert {tuple(args.args[1]) for args in call.await_args_list} <= {
        ("claims", "policy"),
        ("new",),
    }
    release.set()
    results = await asyncio.gather(first, second, return_exceptions=True)
    assert not embedding._pending
    if failure:
        assert all(isinstance(result, RuntimeError) for result in results)
        failure = False
        assert (await embedding.embed_query("policy"))[0] == [6.0]
    else:
        assert [found for found, _ in results] == [[[6.0], [6.0]], [[6.0], [3.0]]]
        assert call.await_count == 2


async def test_one_cancelled_waiter_does_not_cancel_a_shared_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    started, release = asyncio.Event(), asyncio.Event()

    async def vectors(*args: object) -> tuple[list[list[float]], str]:
        started.set()
        await release.wait()
        return [[1.0]], "gemma@1"

    call = AsyncMock(side_effect=vectors)
    monkeypatch.setattr(embedding, "_vectors", call)
    first = asyncio.create_task(embedding.embed_query("claims"))
    await started.wait()
    second = asyncio.create_task(embedding.embed_query("claims"))
    await asyncio.sleep(0)
    first.cancel()
    with suppress(asyncio.CancelledError):
        await first
    release.set()
    assert (await second)[0] == [1.0] and call.await_count == 1
    assert (await embedding.embed_query("claims"))[0] == [1.0] and not embedding._pending


@pytest.mark.parametrize(
    "problem",
    [
        httpx.Response(503, headers={"Retry-After": "1"}),
        httpx.Response(429),
        httpx.Response(500),
        httpx.ConnectError("Encoder is restarting"),
        httpx.RemoteProtocolError("Encoder disconnected"),
    ],
    ids=["busy", "limit", "error", "connection", "disconnect"],
)
async def test_every_service_error_or_lost_connection_raises_on_the_first_request(
    monkeypatch: pytest.MonkeyPatch, problem: object
) -> None:
    given = {"vectors": [[1.0]], "model": "gemma@1"}
    answer = AsyncMock(side_effect=[problem, httpx.Response(200, json=given)])
    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://encoder", transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    with pytest.raises((httpx.HTTPStatusError, httpx.TransportError)):
        await embedding.embed_query("Policy")
    assert answer.await_count == 1
    # A failed query frees its place, so a later call asks again on its own.
    assert not embedding._pending and not embedding._queries
    assert (await embedding.embed_query("Policy"))[0] == [1.0]


@pytest.mark.parametrize("problem", [httpx.UnsupportedProtocol, httpx.LocalProtocolError])
async def test_permanent_transport_configuration_errors_fail_without_retry(
    monkeypatch: pytest.MonkeyPatch, problem: type[httpx.TransportError]
) -> None:
    transport = AsyncMock(side_effect=problem("Invalid request configuration"))
    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://encoder", transport=httpx.MockTransport(transport)),
    )
    with pytest.raises(problem):
        await embedding._vectors("query", ["Policy"])
    assert transport.await_count == 1


async def test_long_input_lists_go_in_requests_within_the_service_limit(
    requests: list[dict],
) -> None:
    texts = [f"passage {n}" for n in range(embedding.MAX_INPUTS * 2 + 3)]
    vectors, _ = await embedding.embed_documents(texts, [f"title {n}" for n in range(len(texts))])
    assert len(vectors) == len(texts)
    assert [len(r["inputs"]) for r in requests] == [embedding.MAX_INPUTS, embedding.MAX_INPUTS, 3]
    assert requests[-1]["titles"] == [f"title {n}" for n in range(len(texts))][-3:]


async def test_one_call_answered_by_two_models_fails_rather_than_mixing_their_vectors(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    models = iter(["gemma@1", "gemma@2"])

    def answer(request: httpx.Request) -> httpx.Response:
        inputs = json.loads(request.content)["inputs"]
        return httpx.Response(200, json={"vectors": [[1.0]] * len(inputs), "model": next(models)})

    transport = httpx.MockTransport(answer)
    monkeypatch.setattr(
        embedding, "_client", httpx.AsyncClient(base_url="http://encoder", transport=transport)
    )
    with pytest.raises(RuntimeError, match="answered one call with models"):
        await embedding.embed_documents(["passage"] * (embedding.MAX_INPUTS + 1))


async def test_nothing_to_embed_asks_the_service_nothing_and_names_no_model(
    requests: list[dict],
) -> None:
    assert await embedding.embed_documents([]) == ([], None) and not requests


async def test_a_new_model_drops_the_cached_vectors_of_the_old_one(requests: list[dict]) -> None:
    await embedding.embed_queries(["claims"])
    embedding._queries["policy"] = (embedding._queries["claims"][0], "gemma@0")
    # One call never mixes the vectors of two models.
    with pytest.raises(RuntimeError, match="from models"):
        await embedding.embed_queries(["policy", "new"])
    assert await embedding.embed_query("policy") == ([6.0, 0.5], "gemma@1")
