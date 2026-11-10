"""Chatrooms, their messages, and answer feedback."""

from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, StringConstraints

from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.chat.stream import SSE_HEADERS, answer_events, with_heartbeat
from knowledge_assistant.chatrooms.service import (
    acquire_answer_lock,
    create_chatroom,
    delete_chatroom,
    document_statuses,
    get_owned_chatroom,
)
from knowledge_assistant.chatrooms.views import chatroom_out, message_out
from knowledge_assistant.clients.mongo import chatrooms, documents, messages
from knowledge_assistant.metrics import CHAT_FEEDBACK
from knowledge_assistant.personal_memory.service import personal_memory
from knowledge_assistant.settings import settings
from knowledge_assistant.shared import rate_limit
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.spaces.catalog import SpaceId
from knowledge_assistant.usage.totals import check_daily_cap

router = APIRouter(tags=["chatrooms"])


MAX_SCOPE = 5
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class ChatroomCreate(BaseModel):
    title: str | None = Field(None, max_length=100)
    space_ids: list[SpaceId] | None = None
    document_ids: list[str] | None = Field(None, max_length=MAX_SCOPE)


class ChatroomUpdate(BaseModel):
    title: Title | None = None
    space_ids: list[SpaceId] | None = None
    # An empty list lifts the scope, so answers use the whole of the chat's spaces again.
    document_ids: list[str] | None = Field(None, max_length=MAX_SCOPE)


class MessageCreate(BaseModel):
    content: str = Field(max_length=10_000)
    reasoning_effort: Literal["low", "medium", "high"] | None = None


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
async def list_chatrooms(user: CurrentUser) -> dict:
    cursor = chatrooms.find({"user_id": user["_id"], "deleted_at": None}).sort("updated_at", -1)
    items = [chatroom_out(c) for c in await cursor.to_list()]
    return {"items": items, "max_chatrooms": settings.max_chatrooms}


@router.post("/chatrooms", status_code=201)
async def add_chatroom(body: ChatroomCreate, user: CurrentUser) -> dict:
    scope = await _scope(body.document_ids) if body.document_ids else []
    space_ids = _scope_spaces(scope) or _space_ids(body.space_ids, [user["department"]])
    return chatroom_out(await create_chatroom(user, body.title, space_ids, scope))


@router.patch("/chatrooms/{chatroom_id}")
async def update_chatroom(chatroom_id: str, body: ChatroomUpdate, user: CurrentUser) -> dict:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    changes = body.model_dump(exclude_none=True)
    if "space_ids" in changes:
        changes["space_ids"] = _space_ids(changes["space_ids"], [])
    if "document_ids" in changes:
        scope = await _scope(changes.pop("document_ids"))
        changes["documents"] = scope
        if scope:
            changes["space_ids"] = _scope_spaces(scope)
    if "title" in changes:
        changes["title_source"] = "user"
    if changes:
        changes["updated_at"] = now()
        await chatrooms.update_one({"_id": chatroom["_id"]}, {"$set": changes})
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
            anchor = await messages.find_one({"_id": ObjectId(before), **query})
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
    found = await messages.find(query).sort(newest_first).limit(limit + 1).to_list()
    statuses = await document_statuses(found[:limit])
    return {
        "items": [message_out(m, statuses) for m in found[:limit]],
        "has_more": len(found) > limit,
    }


@router.post("/chatrooms/{chatroom_id}/messages")
async def send_message(
    chatroom_id: str, body: MessageCreate, user: CurrentUser
) -> StreamingResponse:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    await rate_limit.hit("chat", str(user["_id"]), 10, 60)
    await check_daily_cap(user)
    lock = await acquire_answer_lock(chatroom["_id"])
    if lock is None:
        raise ApiError(
            409, "MESSAGE_IN_PROGRESS", "An answer is still being written in this chatroom."
        )
    return StreamingResponse(
        with_heartbeat(answer_events(chatroom, user, body.content, lock, body.reasoning_effort)),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


@router.post("/messages/{message_id}/feedback")
async def give_feedback(message_id: str, body: FeedbackBody, user: CurrentUser) -> dict:
    if body.reason and body.rating != "down":
        raise ApiError(422, "REASON_NEEDS_DOWN", "A reason goes with a thumbs-down only.")
    feedback = {"rating": body.rating, "reason": body.reason, "comment": body.comment, "at": now()}
    try:
        result = await messages.update_one(
            {"_id": ObjectId(message_id), "user_id": user["_id"], "role": "assistant"},
            {"$set": {"feedback": feedback}},
        )
    except InvalidId:
        raise not_found() from None
    if result.matched_count == 0:
        raise not_found()
    CHAT_FEEDBACK.labels(body.rating).inc()
    return {**feedback, "at": iso(feedback["at"])}


@router.delete("/messages/{message_id}/feedback", status_code=204)
async def remove_feedback(message_id: str, user: CurrentUser) -> None:
    """Takes a rating back, so the answer has none."""
    try:
        result = await messages.update_one(
            {"_id": ObjectId(message_id), "user_id": user["_id"], "role": "assistant"},
            {"$set": {"feedback": None}},
        )
    except InvalidId:
        raise not_found() from None
    if result.matched_count == 0:
        raise not_found()
