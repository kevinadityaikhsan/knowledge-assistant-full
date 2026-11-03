"""Client for the embedding service."""

from typing import Literal

import httpx

from knowledge_assistant.settings import settings

_client = httpx.AsyncClient(base_url=settings.embedding_url, timeout=300)


async def embed(
    kind: Literal["query", "document"], inputs: list[str], titles: list[str] | None = None
) -> list[list[float]]:
    response = await _client.post("/embed", json={"type": kind, "inputs": inputs, "titles": titles})
    response.raise_for_status()
    return response.json()["vectors"]


async def embed_query(text: str) -> list[float]:
    return (await embed("query", [text]))[0]
