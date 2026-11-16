"""Shared knowledge spaces managed by administrators."""

from knowledge_assistant.clients.mongo import spaces
from knowledge_assistant.shared.catalog import CatalogId, entries, require_entry
from knowledge_assistant.shared.errors import not_found

SpaceId = CatalogId


async def space_catalog() -> dict[str, dict]:
    return {entry["id"]: entry for entry in await entries(spaces)}


async def require_space(space_id: SpaceId) -> None:
    await require_entry(spaces, space_id)


async def validate_spaces(space_ids: list[str]) -> None:
    found = await spaces.find({"_id": {"$in": space_ids}}, {"_id": 1}).to_list()
    if set(space_ids) != {entry["_id"] for entry in found}:
        raise not_found()
