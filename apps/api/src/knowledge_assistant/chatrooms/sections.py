"""Owner-managed chat sections and their display order."""

from typing import Annotated, Self

from bson import ObjectId
from fastapi import APIRouter
from pydantic import BaseModel, StringConstraints, model_validator

from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.clients.mongo import chatrooms, users
from knowledge_assistant.shared.errors import ApiError, not_found

router = APIRouter(tags=["chatrooms"])
SectionId = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")]
SectionName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]


class SectionBody(BaseModel):
    name: SectionName


class SectionOrder(BaseModel):
    ids: list[SectionId]

    @model_validator(mode="after")
    def unique(self) -> Self:
        if len(self.ids) != len(set(self.ids)):
            raise ValueError("Each section must appear once.")
        return self


def section_ids(user: dict) -> list[str]:
    return [section["id"] for section in user.get("chat_sections", [])]


def current_section(chatroom: dict, user: dict) -> str | None:
    section = chatroom.get("section_id")
    return section if section in section_ids(user) else None


async def has_section(user: dict, section_id: str) -> bool:
    return bool(
        await users.find_one({"_id": user["_id"], "chat_sections.id": section_id}, {"_id": 1})
    )


@router.get("/chat-sections")
async def list_sections(user: CurrentUser) -> dict:
    return {"items": user.get("chat_sections", [])}


@router.post("/chat-sections", status_code=201)
async def create_section(body: SectionBody, user: CurrentUser) -> dict:
    section = {"id": str(ObjectId()), "name": body.name}
    await users.update_one({"_id": user["_id"]}, {"$push": {"chat_sections": section}})
    return section


@router.put("/chat-sections/order")
async def order_sections(body: SectionOrder, user: CurrentUser) -> dict:
    sections = user.get("chat_sections", [])
    if set(body.ids) != set(section_ids(user)):
        raise ApiError(409, "SECTIONS_CHANGED", "Sections changed. Reload them before reordering.")
    indexed = {section["id"]: section for section in sections}
    ordered = [indexed[key] for key in body.ids]
    if ordered != sections:
        result = await users.update_one(
            {"_id": user["_id"], "chat_sections": sections},
            {"$set": {"chat_sections": ordered}},
        )
        if not result.matched_count:
            raise ApiError(
                409, "SECTIONS_CHANGED", "Sections changed. Reload them before reordering."
            )
    return {"items": ordered}


@router.patch("/chat-sections/{section_id}")
async def rename_section(section_id: str, body: SectionBody, user: CurrentUser) -> dict:
    result = await users.update_one(
        {"_id": user["_id"], "chat_sections.id": section_id},
        {"$set": {"chat_sections.$.name": body.name}},
    )
    if not result.matched_count:
        raise not_found()
    return {"id": section_id, "name": body.name}


@router.delete("/chat-sections/{section_id}", status_code=204)
async def delete_section(section_id: str, user: CurrentUser) -> None:
    result = await users.update_one(
        {"_id": user["_id"], "chat_sections.id": section_id},
        {"$pull": {"chat_sections": {"id": section_id}}},
    )
    if not result.matched_count:
        raise not_found()
    await chatrooms.update_many(
        {"user_id": user["_id"], "section_id": section_id}, {"$set": {"section_id": None}}
    )
