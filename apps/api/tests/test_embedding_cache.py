"""Query vectors are cached by text, least recently used out first; documents never are."""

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


@pytest.mark.parametrize("failure", [False, True])
async def test_concurrent_misses_share_work_and_recover_from_failure(
    monkeypatch: pytest.MonkeyPatch, failure: bool
) -> None:
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    started, release = asyncio.Event(), asyncio.Event()

    async def vectors(
        kind: str, inputs: list[str], titles: list[str] | None = None
    ) -> list[list[float]]:
        started.set()
        await release.wait()
        if failure:
            raise RuntimeError("Encoder unavailable")
        return [[float(len(text))] for text in inputs]

    call = AsyncMock(side_effect=vectors)
    monkeypatch.setattr(embedding, "_vectors", call)
    first = asyncio.create_task(embedding.embed("query", ["claims", "policy"]))
    await started.wait()
    second = asyncio.create_task(embedding.embed("query", ["policy", "new"]))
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
        assert await embedding.embed_query("policy") == [6.0]
    else:
        assert results == [[[6.0], [6.0]], [[6.0], [3.0]]]
        assert call.await_count == 2


async def test_one_cancelled_waiter_does_not_cancel_a_shared_query(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    started, release = asyncio.Event(), asyncio.Event()

    async def vectors(*args: object) -> list[list[float]]:
        started.set()
        await release.wait()
        return [[1.0]]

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
    assert await second == [1.0] and call.await_count == 1
    assert await embedding.embed_query("claims") == [1.0] and not embedding._pending


@pytest.mark.parametrize("problem", ["overload", "connection", "disconnect"])
async def test_transient_encoder_failures_retry_without_changing_inputs(
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    requests: list[dict] = []

    def answer(request: httpx.Request) -> httpx.Response:
        requests.append(json.loads(request.content))
        if len(requests) < 3:
            if problem == "connection":
                raise httpx.ConnectError("Encoder is restarting")
            if problem == "disconnect":
                raise httpx.RemoteProtocolError("Encoder disconnected")
            return httpx.Response(503, headers={"Retry-After": "1"})
        return httpx.Response(200, json={"vectors": [[1.0]]})

    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://encoder", transport=httpx.MockTransport(answer)),
    )
    sleep = AsyncMock()
    monkeypatch.setattr(embedding.asyncio, "sleep", sleep)
    assert await embedding._vectors("document", ["Policy"], ["Title"]) == [[1.0]]
    assert len(requests) == 3 and requests[0] == requests[1] == requests[2]
    assert sleep.await_count == 2
    assert 1 <= sleep.await_args_list[0].args[0] <= 1.25
    assert 2 <= sleep.await_args_list[1].args[0] <= 2.5


@pytest.mark.parametrize("status", [429, 500, 503])
async def test_unmarked_service_errors_are_not_retried(
    monkeypatch: pytest.MonkeyPatch, status: int
) -> None:
    transport = AsyncMock(return_value=httpx.Response(status))
    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://encoder", transport=httpx.MockTransport(transport)),
    )
    with pytest.raises(httpx.HTTPStatusError):
        await embedding._vectors("query", ["Policy"])
    assert transport.await_count == 1


@pytest.mark.parametrize("problem", ["overload", "connection"])
async def test_transient_failure_deadline_releases_shared_work_for_retry(
    monkeypatch: pytest.MonkeyPatch,
    problem: str,
) -> None:
    answer = AsyncMock(return_value=httpx.Response(503, headers={"Retry-After": "1"}))
    if problem == "connection":
        answer.side_effect = httpx.ConnectError("Encoder is restarting")
    monkeypatch.setattr(
        embedding,
        "_client",
        httpx.AsyncClient(base_url="http://encoder", transport=httpx.MockTransport(answer)),
    )
    monkeypatch.setattr(embedding, "REQUEST_TIMEOUT", 0.01)
    monkeypatch.setattr(embedding, "_queries", OrderedDict())
    monkeypatch.setattr(embedding, "_pending", {})
    with pytest.raises(TimeoutError):
        await embedding.embed_query("Policy")
    assert not embedding._pending and not embedding._queries
    answer.side_effect = None
    answer.return_value = httpx.Response(200, json={"vectors": [[1.0]]})
    assert await embedding.embed_query("Policy") == [1.0]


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
    vectors = await embedding.embed("document", texts, [f"title {n}" for n in range(len(texts))])
    assert len(vectors) == len(texts)
    assert [len(r["inputs"]) for r in requests] == [embedding.MAX_INPUTS, embedding.MAX_INPUTS, 3]
    assert requests[-1]["titles"] == [f"title {n}" for n in range(len(texts))][-3:]
