"""Authenticated application operations on the shared memory runtime."""

import secrets
from typing import Annotated

from bson import ObjectId
from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from knowledge_assistant.clients.mongo import users
from knowledge_assistant.personal_memory.router import MemoryBody, MemorySettings
from knowledge_assistant.personal_memory.runtime import personal_memory
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, not_found


async def authenticate(request: Request) -> None:
    if not settings.mem0_api_key or not secrets.compare_digest(
        request.headers.get("x-api-key", ""), settings.mem0_api_key
    ):
        raise ApiError(401, "UNAUTHORIZED", "Service authentication required.")
    request.state.auth_type = "admin_api_key"


async def owner(user_id: str) -> dict:
    if not ObjectId.is_valid(user_id):
        raise not_found()
    user = await users.find_one({"_id": ObjectId(user_id), "is_active": True})
    if user is None:
        raise not_found()
    return user


Owner = Annotated[dict, Depends(owner)]
router = APIRouter(prefix="/internal/users/{user_id}", dependencies=[Depends(authenticate)])


class Question(BaseModel):
    question: str = Field(min_length=1, max_length=2000)


class Save(MemoryBody):
    room_id: str | None = None


@router.get("/memories")
async def listing(user: Owner) -> list[dict]:
    return await personal_memory.listing(str(user["_id"]))


@router.post("/memories", status_code=204)
async def save(body: Save, user: Owner) -> None:
    await personal_memory.save(user, body.text, body.room_id)


@router.patch("/memories/{memory_id}", status_code=204)
async def edit(memory_id: str, body: MemoryBody, user: Owner) -> None:
    await personal_memory.edit(str(user["_id"]), memory_id, body.text)


@router.delete("/memories", status_code=204)
async def forget(user: Owner, memory_id: str | None = None, room_id: str | None = None) -> None:
    """Forgets one memory, those from one chat, or all of the account's when neither is given."""
    if room_id is not None and not ObjectId.is_valid(room_id):
        raise not_found()
    await personal_memory.forget(str(user["_id"]), memory_id, room_id)


@router.patch("/settings", status_code=204)
async def configure(body: MemorySettings, user: Owner) -> None:
    await personal_memory.set_enabled(str(user["_id"]), body.enabled)


@router.post("/recall")
async def recall(body: Question, user: Owner) -> list[dict]:
    return await personal_memory.recall(user, body.question)
