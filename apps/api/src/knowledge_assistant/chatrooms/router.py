"""Chatrooms, their messages, and answer feedback."""

from collections.abc import AsyncIterator
from contextlib import aclosing
from functools import partial
from typing import Annotated, Literal

from ag_ui.core import RunAgentInput
from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, ValidationError
from starlette.types import Receive, Scope, Send

from knowledge_assistant.auth import rate_limit
from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.chat.agui import events as agui_events
from knowledge_assistant.chat.lock import acquire_answer_lock, release_answer_lock
from knowledge_assistant.chat.stream import SSE_HEADERS, answer_data, answer_events, with_heartbeat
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
from knowledge_assistant.usage.totals import check_daily_cap
from knowledge_assistant.visualizations import service as visuals
from knowledge_assistant.visualizations.models import UI_TOOL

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


class MessageCreate(BaseModel):
    content: str = Field(max_length=10_000)
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    visualization_id: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    visualization_activity_id: str | None = Field(None, min_length=1, max_length=150)
    visualization_requested: StrictBool = False


class RunOptions(BaseModel):
    model_config = ConfigDict(extra="forbid")
    reasoning_effort: Literal["low", "medium", "high"] | None = None
    visualization_id: str | None = Field(None, pattern=r"^[0-9a-f]{24}$")
    visualization_activity_id: str | None = Field(None, min_length=1, max_length=150)
    visualization_requested: StrictBool = False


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


@router.post("/chatrooms/{chatroom_id}/messages")
async def send_message(
    chatroom_id: str, body: MessageCreate, user: CurrentUser
) -> StreamingResponse:
    return await answer_response(chatroom_id, body, user)


@router.post("/agent/run")
async def run_agent(body: RunAgentInput, user: CurrentUser) -> StreamingResponse:
    if (
        not 1 <= len(body.run_id) <= 128
        or not body.messages
        or len(body.messages) > 100
        or len(body.model_dump_json()) > 300_000
        or body.resume
        or body.state not in (None, {})
    ):
        raise ApiError(422, "BAD_REQUEST", "The run input is invalid.")
    if body.messages[-1].role == "tool":
        return await acknowledge(body, user)
    if body.messages[-1].role != "user" or not isinstance(body.messages[-1].content, str):
        raise ApiError(422, "BAD_REQUEST", "End the run input with a user text message.")
    # The client's tool list only says whether it renders interactive answers; the server
    # defines the tool, and the client's context never reaches a prompt.
    if len(body.tools or []) > 1 or any(tool.name != UI_TOOL["name"] for tool in body.tools or []):
        raise ApiError(422, "BAD_REQUEST", "The frontend tools are invalid.")
    try:
        props = body.forwarded_props or {}
        if not isinstance(props, dict):
            raise TypeError("Run options must be an object.")
        options = RunOptions.model_validate(
            {
                key: props[key]
                for key in (
                    "reasoning_effort",
                    "visualization_id",
                    "visualization_activity_id",
                    "visualization_requested",
                )
                if key in props
            }
        )
        message = MessageCreate(content=body.messages[-1].content, **options.model_dump())
    except (TypeError, ValidationError):
        raise ApiError(422, "BAD_REQUEST", "The message or run options are invalid.") from None
    return await answer_response(body.thread_id, message, user, body)


async def acknowledge(body: RunAgentInput, user: dict) -> StreamingResponse:
    room = await get_owned_chatroom(body.thread_id, user)
    results = []
    for message in reversed(body.messages):
        if message.role != "tool":
            break
        results.append(message)
    call_ids = [message.tool_call_id for message in results]
    saved = await messages.find_one(
        {
            "chatroom_id": room["_id"],
            "user_id": user["_id"],
            "role": "assistant",
            "tool_call_ids": {"$all": call_ids},
            "status": "completed",
        }
    )
    if saved is None or set(call_ids) != set(saved.get("tool_call_ids", [])):
        raise ApiError(422, "BAD_REQUEST", "The UI acknowledgement does not match a saved answer.")

    async def source() -> AsyncIterator[dict]:
        yield {
            "event": "done",
            "data": {
                "message_id": str(saved["_id"]),
                "status": saved["status"],
            },
        }

    return StreamingResponse(
        agui_events(source(), body.thread_id, body.run_id),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


async def answer_response(
    chatroom_id: str, body: MessageCreate, user: dict, run: RunAgentInput | None = None
) -> StreamingResponse:
    chatroom = await get_owned_chatroom(chatroom_id, user)
    if body.visualization_activity_id and not body.visualization_id:
        raise ApiError(422, "BAD_REQUEST", "Select the saved view that owns this activity.")
    if replay := await saved_response(chatroom, user, body, run):
        return replay
    # A selected view is checked before the stream starts, so its errors are plain responses.
    visual = (
        await visuals.context(chatroom, user, body.visualization_id, body.visualization_activity_id)
        if body.visualization_id
        else None
    )
    if body.visualization_id and visual is None:
        raise not_found()
    await rate_limit.hit("chat", str(user["_id"]), 10, 60)
    # shortcut: the cap is checked before each answer, so answers running at once in different
    # chats can pass it together; reserve spend before answering when the cap must be exact.
    await check_daily_cap(user)
    lock = await acquire_answer_lock(chatroom["_id"])
    if lock is None:
        raise ApiError(
            409, "MESSAGE_IN_PROGRESS", "An answer is still being written in this chatroom."
        )
    try:
        replay = await saved_response(chatroom, user, body, run)
        # The answer uses the chat's settings as they are once it holds the chat.
        chatroom = await get_owned_chatroom(chatroom_id, user)
    except BaseException:
        await release_answer_lock(chatroom["_id"], lock)
        raise
    if replay:
        await release_answer_lock(chatroom["_id"], lock)
        return replay
    if run is None:
        source = answer_events(
            chatroom,
            user,
            body.content,
            lock,
            body.reasoning_effort,
            body.visualization_id,
            body.visualization_activity_id,
            body.visualization_requested,
            visual,
        )
    else:
        source = agui_events(
            answer_data(
                chatroom,
                user,
                body.content,
                lock,
                body.reasoning_effort,
                body.visualization_id,
                bool(run.tools),
                run.run_id,
                body.visualization_activity_id,
                body.visualization_requested,
                visual,
            ),
            chatroom_id,
            run.run_id,
        )
    return AnswerResponse(source, chatroom["_id"], lock)


class AnswerResponse(StreamingResponse):
    """An answer stream holding its chat's answer lock. A started stream releases the lock once
    the answer is saved; a client that leaves before the stream starts releases it here."""

    def __init__(self, source: AsyncIterator[str], chatroom_id: ObjectId, lock: str) -> None:
        self.started = False
        self.release = partial(release_answer_lock, chatroom_id, lock)

        async def tracked() -> AsyncIterator[str]:
            self.started = True
            async with aclosing(source) as events:
                async for item in events:
                    yield item

        super().__init__(
            with_heartbeat(tracked()), media_type="text/event-stream", headers=SSE_HEADERS
        )

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            if not self.started:
                await self.release()


async def saved_response(
    room: dict, user: dict, body: MessageCreate, run: RunAgentInput | None
) -> StreamingResponse | None:
    if run is None:
        return None
    saved = await messages.find_one(
        {
            "chatroom_id": room["_id"],
            "user_id": user["_id"],
            "role": "assistant",
            "run_id": run.run_id,
        }
    )
    if saved is None:
        return None
    request = {
        "visualization_id": body.visualization_id,
        "visualization_activity_id": body.visualization_activity_id,
        "visualization_requested": body.visualization_requested,
    }
    if saved["question"] != body.content or saved.get("request") != request:
        raise ApiError(409, "RUN_CHANGED", "This run ID belongs to another request.")
    eligible = await visuals.active_sources(saved, room) == saved.get("visualization_sources", [])

    async def source() -> AsyncIterator[dict]:
        yield {"event": "accepted", "data": {}}
        activities = {
            item["id"]: item for item in saved.get("visualization", {}).get("activities", [])
        }
        for part in saved.get("parts", []):
            if part["type"] == "text":
                yield {"event": "token", "data": {"id": part["id"], "text": part["text"]}}
            elif eligible and part["id"] in activities:
                item = activities[part["id"]]
                yield {
                    "event": "protocol",
                    "data": {
                        "type": "ACTIVITY_SNAPSHOT",
                        "messageId": item["id"],
                        "activityType": item["activityType"],
                        "content": item["content"],
                    },
                }
        if saved["status"] == "failed":
            yield {
                "event": "error",
                "data": {"code": "UPSTREAM_ERROR", "message": "The answer failed."},
            }
        yield {
            "event": "done",
            "data": {"message_id": str(saved["_id"]), "status": saved["status"]},
        }

    return StreamingResponse(
        with_heartbeat(agui_events(source(), run.thread_id, run.run_id)),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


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
