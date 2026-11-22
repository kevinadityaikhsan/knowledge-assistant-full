"""The signed-in user's saved memories and memory preference."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field, field_validator

from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.personal_memory.service import enabled, item, personal_memory
from knowledge_assistant.settings import settings
from knowledge_assistant.shared import rate_limit
from knowledge_assistant.shared.pagination import Page

router = APIRouter(tags=["personal memory"])


class MemoryBody(BaseModel):
    text: str = Field(min_length=1, max_length=500)

    # The limits apply to the text as it is saved, without surrounding spaces.
    @field_validator("text", mode="before")
    @classmethod
    def stripped(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class MemorySettings(BaseModel):
    enabled: bool


async def limit_changes(user: CurrentUser) -> None:
    await rate_limit.hit("other", f"memory:{user['_id']}", 30, 60)


@router.get("/me/memories")
async def list_memories(user: CurrentUser, page: Annotated[Page, Depends()]) -> dict:
    records = await personal_memory.listing(str(user["_id"]))
    records.sort(
        key=lambda record: record.get("updated_at") or record.get("created_at") or "", reverse=True
    )
    return {
        **page.result(
            [item(record) for record in records[page.skip : page.skip + page.page_size]],
            len(records),
        ),
        "enabled": enabled(user),
        "limit": settings.max_saved_memories,
    }


@router.patch("/me/memories/settings", dependencies=[Depends(limit_changes)])
async def memory_settings(body: MemorySettings, user: CurrentUser) -> dict:
    await personal_memory.set_enabled(str(user["_id"]), body.enabled)
    return {"enabled": body.enabled}


@router.post("/me/memories", status_code=201, dependencies=[Depends(limit_changes)])
async def add_memory(body: MemoryBody, user: CurrentUser) -> dict:
    await personal_memory.save(user, body.text)
    return {"saved": True}


@router.patch("/me/memories/{memory_id}", dependencies=[Depends(limit_changes)])
async def edit_memory(memory_id: str, body: MemoryBody, user: CurrentUser) -> dict:
    await personal_memory.edit(str(user["_id"]), memory_id, body.text)
    return {"saved": True}


@router.delete("/me/memories/{memory_id}", status_code=204, dependencies=[Depends(limit_changes)])
async def delete_memory(memory_id: str, user: CurrentUser) -> None:
    await personal_memory.forget(str(user["_id"]), memory_id=memory_id)


@router.delete("/me/memories", status_code=204, dependencies=[Depends(limit_changes)])
async def clear_memories(user: CurrentUser) -> None:
    await personal_memory.forget(str(user["_id"]))
