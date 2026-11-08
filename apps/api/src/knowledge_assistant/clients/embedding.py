"""Client for the embedding service."""

from array import array
from collections import OrderedDict
from typing import Literal

import httpx

from knowledge_assistant.settings import settings

QUERY_CACHE_SIZE = 1024

_client = httpx.AsyncClient(base_url=settings.embedding_url, timeout=300)
# Query vectors by text, least recently used first: a repeated question or search skips the model.
_queries: OrderedDict[str, array] = OrderedDict()


async def _vectors(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> list[list[float]]:
    response = await _client.post("/embed", json={"type": kind, "inputs": inputs, "titles": titles})
    response.raise_for_status()
    return response.json()["vectors"]


async def embed(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> list[list[float]]:
    """Vectors in the order of `inputs`; queries come from the cache when they were seen."""
    if kind == "document" or titles:
        return await _vectors(kind, inputs, titles)
    vectors = {text: _queries[text] for text in inputs if text in _queries}
    missing = [text for text in dict.fromkeys(inputs) if text not in vectors]
    if missing:
        for text, vector in zip(missing, await _vectors(kind, missing), strict=True):
            vectors[text] = array("d", vector)
    for text in inputs:
        _queries[text] = vectors[text]
        _queries.move_to_end(text)
    while len(_queries) > QUERY_CACHE_SIZE:
        _queries.popitem(last=False)
    return [list(vectors[text]) for text in inputs]


async def embed_query(text: str) -> list[float]:
    return (await embed("query", [text]))[0]
