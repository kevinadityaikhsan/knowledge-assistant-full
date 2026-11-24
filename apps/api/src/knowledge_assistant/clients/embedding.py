"""Client for the embedding service."""

import asyncio
import random
from array import array
from collections import OrderedDict
from typing import Literal

import httpx

from knowledge_assistant.settings import settings

QUERY_CACHE_SIZE = 1024
REQUEST_TIMEOUT = 300
# The embedding service's limit of inputs per request, beyond which lists are split.
MAX_INPUTS = 64

_client = httpx.AsyncClient(base_url=settings.embedding_url, timeout=REQUEST_TIMEOUT)
# Query vectors by text, least recently used first: a repeated question or search skips the model.
_queries: OrderedDict[str, array] = OrderedDict()
_pending: dict[str, asyncio.Task[dict[str, array]]] = {}


async def _vectors(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> list[list[float]]:
    vectors = []
    for start in range(0, len(inputs), MAX_INPUTS):
        batch = slice(start, start + MAX_INPUTS)
        vectors += await _request(kind, inputs[batch], None if titles is None else titles[batch])
    return vectors


async def _request(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None
) -> list[list[float]]:
    delay = 1.0
    async with asyncio.timeout(REQUEST_TIMEOUT):
        while True:
            try:
                response = await _client.post(
                    "/embed", json={"type": kind, "inputs": inputs, "titles": titles}
                )
            except (httpx.NetworkError, httpx.RemoteProtocolError, httpx.TimeoutException):
                response = None
            if response is None or (
                response.status_code == 503 and response.headers.get("Retry-After") == "1"
            ):
                await asyncio.sleep(random.uniform(delay, delay * 1.25))
                delay = min(delay * 2, 8)
                continue
            response.raise_for_status()
            return response.json()["vectors"]


async def _query_vectors(inputs: list[str]) -> dict[str, array]:
    try:
        found = {
            text: array("d", vector)
            for text, vector in zip(inputs, await _vectors("query", inputs), strict=True)
        }
        _queries.update(found)
        for text in found:
            _queries.move_to_end(text)
        while len(_queries) > QUERY_CACHE_SIZE:
            _queries.popitem(last=False)
        return found
    finally:
        for text in inputs:
            _pending.pop(text, None)


async def embed(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> list[list[float]]:
    """Vectors in the order of `inputs`, with queries seen before taken from the cache."""
    if kind == "document" or titles:
        return await _vectors(kind, inputs, titles)
    vectors = {text: _queries[text] for text in inputs if text in _queries}
    missing = [
        text for text in dict.fromkeys(inputs) if text not in vectors and text not in _pending
    ]
    if missing:
        task = asyncio.create_task(_query_vectors(missing))
        _pending.update((text, task) for text in missing)
    tasks = {_pending[text] for text in inputs if text not in vectors}
    for found in await asyncio.gather(*(asyncio.shield(task) for task in tasks)):
        vectors.update(found)
    for text in inputs:
        _queries[text] = vectors[text]
        _queries.move_to_end(text)
    while len(_queries) > QUERY_CACHE_SIZE:
        _queries.popitem(last=False)
    return [list(vectors[text]) for text in inputs]


async def embed_query(text: str) -> list[float]:
    return (await embed("query", [text]))[0]
