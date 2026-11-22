"""Chatrooms, their messages, and answer feedback."""

from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, StringConstraints

from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.chatrooms.service import (
    SectionId,
    create_chatroom,
    current_section,
    delete_chatroom,
    get_owned_chatroom,
    has_section,
    section_ids,
)
from knowledge_assistant.chatrooms.views import chatroom_out, message_out
from knowledge_assistant.clients.mongo import chatrooms, documents, messages
from knowledge_assistant.documents.citations import document_statuses
from knowledge_assistant.metrics import CHAT_FEEDBACK
from knowledge_assistant.personal_memory.service import personal_memory
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.spaces.catalog import SpaceId, validate_spaces

router = APIRouter(tags=["chatrooms"])


MAX_SCOPE = 5
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ChatroomCreate(BaseModel):
    title: str | None = Field(None, max_length=100)
    space_ids: list[SpaceId] | None = None
    document_ids: list[str] | None = Field(None, max_length=MAX_SCOPE)


class ChatroomUpdate(BaseModel):
    title: Title | None = None
    section_id: SectionId | None = None
    space_ids: list[SpaceId] | None = None
    # An empty list lifts the scope, so answers use the whole of the chat's spaces again.
    document_ids: list[str] | None = Field(None, max_length=MAX_SCOPE)


class FeedbackBody(BaseModel):
    rating: Literal["up", "down"]
    reason: Literal["wrong", "incomplete", "outdated", "off_topic"] | None = None
    comment: str | None = Field(None, max_length=1000)


def _space_ids(requested: list[str] | None, default: list[str]) -> list[str]:
    space_ids = list(dict.fromkeys(requested)) if requested is not None else default
    if not space_ids:
        raise ApiError(422, "SPACE_REQUIRED", "Turn on at least one space.")
    return space_ids


async def _scope(document_ids: list[str]) -> list[dict]:
    """The active documents a chat may be limited to, with their spaces."""
    try:
        ids = [ObjectId(document_id) for document_id in dict.fromkeys(document_ids)]
    except InvalidId:
        raise not_found() from None
    found = await documents.find(
        {"_id": {"$in": ids}, "status": "indexed"}, {"filename": 1, "space_id": 1}
    ).to_list()
    if len(found) < len(ids):
        raise ApiError(422, "DOCUMENT_NOT_ACTIVE", "Only active documents can scope a chat.")
    return [
        {"id": str(d["_id"]), "filename": d["filename"], "space_id": d["space_id"]} for d in found
    ]


def _scope_spaces(scope: list[dict]) -> list[str]:
    return list(dict.fromkeys(document["space_id"] for document in scope))


@router.get("/chatrooms")
async def list_chatrooms(
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    section_id: str | None = None,
    before: str | None = None,
) -> dict:
    query: dict = {"user_id": user["_id"], "deleted_at": None}
    if section_id == "recent":
        query["section_id"] = {"$nin": section_ids(user)}
    elif section_id is not None:
        if section_id not in section_ids(user):
            raise not_found()
        query["section_id"] = section_id
    if before:
        try:
            anchor = await chatrooms.find_one({"_id": ObjectId(before), **query}, {"updated_at": 1})
        except InvalidId:
            anchor = None
        if anchor is None:
            raise not_found()
        query["$or"] = [
            {"updated_at": {"$lt": anchor["updated_at"]}},
            {"updated_at": anchor["updated_at"], "_id": {"$lt": anchor["_id"]}},
        ]
    found = (
        await chatrooms.find(query)
        .sort([("updated_at", -1), ("_id", -1)])
        .limit(limit + 1)
        .to_list()
    )
    return {
        "items": [
            chatroom_out({**room, "section_id": current_section(room, user)})
            for room in found[:limit]
        ],
        "has_more": len(found) > limit,
    }


@router.get("/chatrooms/{chatroom_id}")
async def read_chatroom(chatroom_id: str, user: CurrentUser) -> dict:
    return chatroom_out(await get_owned_chatroom(chatroom_id, user))


@router.post("/chatrooms", status_code=201)
async def add_chatroom(body: ChatroomCreate, user: CurrentUser) -> dict:
    scope = await _scope(body.document_ids) if body.document_ids else []
    space_ids = _scope_spaces(scope) or _space_ids(body.space_ids, ["default"])
    await validate_spaces(space_ids)
    return chatroom_out(await create_chatroom(user, body.title, space_ids, scope))


async def room_changes(body: ChatroomUpdate, user: dict) -> dict:
    changes = body.model_dump(exclude_none=True)
    if "section_id" in body.model_fields_set:
        if body.section_id is not None and not await has_section(user, body.section_id):
            raise not_found()
        changes["section_id"] = body.section_id
    if "space_ids" in changes:
        changes["space_ids"] = _space_ids(changes["space_ids"], [])
    if "document_ids" in changes:
        scope = await _scope(changes.pop("document_ids"))
        changes["documents"] = scope
        if scope:
            changes["space_ids"] = _scope_spaces(scope)
    if "space_ids" in changes:
        await validate_spaces(changes["space_ids"])
    if "title" in changes:
        changes["title_source"] = "user"
    if changes and set(changes) != {"section_id"}:
        changes["updated_at"] = now()
    return changes


def scope_conflict() -> ApiError:
    return ApiError(
        409, "DOCUMENT_SCOPE_ACTIVE", "Lift the chat's document limit before choosing spaces."
    )


@router.patch("/chatrooms/{chatroom_id}")
async def update_chatroom(chatroom_id: str, body: ChatroomUpdate, user: CurrentUser) -> dict:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    changes = await room_changes(body, user)
    # A chat limited to documents searches their spaces; its spaces change with its documents.
    spaces_only = "space_ids" in changes and "documents" not in changes
    if spaces_only and chatroom["documents"]:
        raise scope_conflict()
    if changes:
        changed = await chatrooms.update_one(
            {
                "_id": chatroom["_id"],
                "user_id": user["_id"],
                "deleted_at": None,
                **({"documents": []} if spaces_only else {}),
            },
            {"$set": changes},
        )
        if not changed.matched_count:
            await get_owned_chatroom(chatroom_id, user)
            raise scope_conflict()
    if body.section_id and not await has_section(user, body.section_id):
        await chatrooms.update_one(
            {"_id": chatroom["_id"], "user_id": user["_id"], "section_id": body.section_id},
            {"$set": {"section_id": None}},
        )
        raise ApiError(
            409, "SECTIONS_CHANGED", "The section is unavailable. Choose another section."
        )
    return chatroom_out({**chatroom, **changes})


@router.delete("/chatrooms/{chatroom_id}", status_code=204)
async def remove_chatroom(
    chatroom_id: str, user: CurrentUser, forget_memories: bool = False
) -> None:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    if forget_memories:
        await personal_memory.forget(str(user["_id"]), room_id=chatroom_id)
    await delete_chatroom(chatroom)


@router.get("/chatrooms/{chatroom_id}/messages")
async def list_messages(
    chatroom_id: str,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    before: str | None = None,
) -> dict:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    query: dict = {"chatroom_id": chatroom["_id"]}
    if before:
        try:
            anchor = await messages.find_one({"_id": ObjectId(before), **query}, {"created_at": 1})
        except InvalidId:
            anchor = None
        if anchor is None:
            raise not_found()
        # Messages saved in the same millisecond are told apart by id.
        query["$or"] = [
            {"created_at": {"$lt": anchor["created_at"]}},
            {"created_at": anchor["created_at"], "_id": {"$lt": anchor["_id"]}},
        ]
    newest_first = [("created_at", -1), ("_id", -1)]
    found = (
        await messages.find(
            query,
            {
                key: 1
                for key in (
                    "chatroom_id",
                    "role",
                    "content",
                    "created_at",
                    "status",
                    "space_ids",
                    "language",
                    "citations",
                    "usage",
                    "latency",
                    "reasoning_effort",
                    "feedback",
                    "suggestions",
                    "parts",
                    "visualization_parent_id",
                    "visualization_error",
                    "visualization.activities.id",
                )
            },
        )
        .sort(newest_first)
        .limit(limit + 1)
        .to_list()
    )
    statuses = await document_statuses(found[:limit])
    return {
        "items": [message_out(m, statuses) for m in found[:limit]],
        "has_more": len(found) > limit,
    }


async def rated_answer(message_id: str, user: dict) -> ObjectId:
    """A completed answer in one of the user's chats, which the user may rate."""
    try:
        message = await messages.find_one(
            {
                "_id": ObjectId(message_id),
                "user_id": user["_id"],
                "role": "assistant",
                "status": "completed",
            },
            {"chatroom_id": 1},
        )
    except InvalidId:
        message = None
    if message is None:
        raise not_found()
    await get_owned_chatroom(str(message["chatroom_id"]), user)
    return message["_id"]


@router.post("/messages/{message_id}/feedback")
async def give_feedback(message_id: str, body: FeedbackBody, user: CurrentUser) -> dict:
    if body.reason and body.rating != "down":
        raise ApiError(422, "REASON_NEEDS_DOWN", "A reason goes with a thumbs-down only.")
    feedback = {"rating": body.rating, "reason": body.reason, "comment": body.comment, "at": now()}
    answer_id = await rated_answer(message_id, user)
    await messages.update_one({"_id": answer_id}, {"$set": {"feedback": feedback}})
    CHAT_FEEDBACK.labels(body.rating).inc()
    return {**feedback, "at": iso(feedback["at"])}


@router.delete("/messages/{message_id}/feedback", status_code=204)
async def remove_feedback(message_id: str, user: CurrentUser) -> None:
    """Takes a rating back, so the answer has none."""
    answer_id = await rated_answer(message_id, user)
    await messages.update_one({"_id": answer_id}, {"$set": {"feedback": None}})
