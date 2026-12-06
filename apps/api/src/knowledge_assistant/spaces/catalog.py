"""Shared knowledge spaces managed by administrators."""

from knowledge_assistant.clients.mongo import spaces
from knowledge_assistant.shared.catalog import CatalogId, entries, require_entry
from knowledge_assistant.shared.errors import not_found

SpaceId = CatalogId


async def space_catalog() -> dict[str, dict]:
    return {entry["id"]: entry for entry in await entries(spaces)}


async def require_space(space_id: SpaceId) -> None:
    await require_entry(spaces, space_id)


async def searched_spaces(space_ids: list[str] | None) -> list[str]:
    """The spaces a chat searches: those named, or every space when none are."""
    named = list(dict.fromkeys(space_ids or []))
    found = await spaces.find({"_id": {"$in": named}} if named else {}, {"_id": 1}).to_list()
    if named and set(named) != {entry["_id"] for entry in found}:
        raise not_found()
    return named or [entry["_id"] for entry in found]
