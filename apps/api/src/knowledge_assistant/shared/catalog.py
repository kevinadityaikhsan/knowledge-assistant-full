"""Named catalogs with stable identifiers and an initial Default entry."""

from typing import Annotated

from bson import ObjectId
from pydantic import BaseModel, StringConstraints
from pymongo import ReturnDocument
from pymongo.asynchronous.collection import AsyncCollection
from pymongo.errors import DuplicateKeyError

from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import now

CatalogId = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9-]{0,63}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
DEFAULT_ID = "default"


class CatalogCreate(BaseModel):
    name: Name
    description: Description = ""


class CatalogUpdate(BaseModel):
    name: Name | None = None
    description: Description | None = None


def entry_out(entry: dict) -> dict:
    return {"id": entry["_id"], "name": entry["name"], "description": entry["description"]}


async def entries(collection: AsyncCollection) -> list[dict]:
    found = await collection.find({}).sort([("name_key", 1), ("_id", 1)]).to_list()
    found.sort(key=lambda entry: entry["_id"] != DEFAULT_ID)
    return [entry_out(entry) for entry in found]


async def require_entry(collection: AsyncCollection, entry_id: str) -> dict:
    entry = await collection.find_one({"_id": entry_id})
    if entry is None:
        raise not_found()
    return entry


async def add_entry(collection: AsyncCollection, body: CatalogCreate) -> dict:
    entry = {
        "_id": str(ObjectId()),
        "name": body.name,
        "name_key": body.name.casefold(),
        "description": body.description,
        "created_at": now(),
        "updated_at": now(),
    }
    try:
        await collection.insert_one(entry)
    except DuplicateKeyError as exc:
        raise ApiError(409, "NAME_EXISTS", "This name is already in use.") from exc
    return entry_out(entry)


async def remove_entry(collection: AsyncCollection, entry_id: str, in_use: str | None) -> None:
    """Deletes an entry that nothing uses, refusing Default and an entry still in use."""
    if entry_id == DEFAULT_ID:
        raise ApiError(409, "INVALID_STATE", "The Default entry cannot be deleted.")
    await require_entry(collection, entry_id)
    if in_use:
        raise ApiError(409, "IN_USE", in_use)
    await collection.delete_one({"_id": entry_id})


async def edit_entry(collection: AsyncCollection, entry_id: str, body: CatalogUpdate) -> dict:
    changes = body.model_dump(exclude_none=True)
    if entry_id == DEFAULT_ID and changes.get("name", "Default") != "Default":
        raise ApiError(409, "INVALID_STATE", "The Default entry cannot be renamed.")
    if "name" in changes:
        changes["name_key"] = changes["name"].casefold()
    if not changes:
        return entry_out(await require_entry(collection, entry_id))
    try:
        entry = await collection.find_one_and_update(
            {"_id": entry_id},
            {"$set": {**changes, "updated_at": now()}},
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as exc:
        raise ApiError(409, "NAME_EXISTS", "This name is already in use.") from exc
    if entry is None:
        raise not_found()
    return entry_out(entry)
