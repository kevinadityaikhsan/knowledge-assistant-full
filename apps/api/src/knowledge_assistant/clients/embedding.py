"""Client for the embedding service."""

import asyncio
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
# Query vectors by text with the model that made them, least recently used first.
_queries: OrderedDict[str, tuple[array, str]] = OrderedDict()
_pending: dict[str, asyncio.Task[dict[str, tuple[array, str]]]] = {}


async def _vectors(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> tuple[list[list[float]], str | None]:
    """The vectors and the one model the service says made them all, None when none was asked."""
    vectors, models = [], set()
    for start in range(0, len(inputs), MAX_INPUTS):
        batch = slice(start, start + MAX_INPUTS)
        found = await _request(kind, inputs[batch], None if titles is None else titles[batch])
        vectors += found["vectors"]
        models.add(found["model"])
    if len(models) > 1:
        raise RuntimeError(f"The embedding service answered one call with models {models}.")
    return vectors, next(iter(models), None)


async def _request(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None
) -> dict:
    # The service answers in turn, so any error is the call's failure and is raised as it comes.
    response = await _client.post("/embed", json={"type": kind, "inputs": inputs, "titles": titles})
    response.raise_for_status()
    return response.json()


async def _query_vectors(inputs: list[str]) -> dict[str, tuple[array, str]]:
    try:
        vectors, model = await _vectors("query", inputs)
        made = str(model)
        found = {text: (array("d", v), made) for text, v in zip(inputs, vectors, strict=True)}
        # A model the service answers with anew makes every vector of another one stale.
        for text in [text for text, (_, made) in _queries.items() if made != model]:
            del _queries[text]
        _queries.update(found)
        for text in found:
            _queries.move_to_end(text)
        while len(_queries) > QUERY_CACHE_SIZE:
            _queries.popitem(last=False)
        return found
    finally:
        for text in inputs:
            _pending.pop(text, None)


async def embed_documents(
    inputs: list[str], titles: list[str] | None = None
) -> tuple[list[list[float]], str | None]:
    """Document vectors in the order of `inputs`, and the model the service says made them."""
    return await _vectors("document", inputs, titles)


async def embed_queries(inputs: list[str]) -> tuple[list[list[float]], str]:
    """Query vectors in the order of `inputs` and their one model, seen ones from the cache."""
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
    models = {vectors[text][1] for text in inputs}
    # Checked before the cache is touched again, so a stale vector a new model evicted stays out.
    if len(models) != 1:
        raise RuntimeError(f"The query vectors of one call come from models {sorted(models)}.")
    for text in inputs:
        _queries[text] = vectors[text]
        _queries.move_to_end(text)
    while len(_queries) > QUERY_CACHE_SIZE:
        _queries.popitem(last=False)
    return [list(vectors[text][0]) for text in inputs], models.pop()


async def embed_query(text: str) -> tuple[list[float], str]:
    """A query's vector and the model that made it."""
    vectors, model = await embed_queries([text])
    return vectors[0], model
