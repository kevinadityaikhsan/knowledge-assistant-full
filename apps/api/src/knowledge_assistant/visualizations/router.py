"""Owned interactive answer snapshots and control state."""

from typing import Annotated

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query
from pydantic import Field

from knowledge_assistant.auth.deps import CurrentUser
from knowledge_assistant.chatrooms.service import get_owned_chatroom
from knowledge_assistant.clients.mongo import messages
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.visualizations import service
from knowledge_assistant.visualizations.models import ControlState

router = APIRouter(tags=["visualizations"])


class ViewUpdate(ControlState):
    revision: int = Field(ge=1)
    activity_id: str = Field(min_length=1, max_length=150)


@router.get("/chatrooms/{chatroom_id}/visualizations")
async def list_visuals(
    chatroom_id: str,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=100)] = 30,
    before: str | None = None,
) -> dict:
    room = await get_owned_chatroom(chatroom_id, user)
    query = {
        "chatroom_id": room["_id"],
        "user_id": user["_id"],
        "status": "completed",
        "visualization.activities": {"$exists": True},
    }
    if before:
        try:
            anchor = await messages.find_one({"_id": ObjectId(before), **query}, {"created_at": 1})
        except InvalidId:
            anchor = None
        if anchor is None:
            raise not_found()
        query["$or"] = [
            {"created_at": {"$lt": anchor["created_at"]}},
            {"created_at": anchor["created_at"], "_id": {"$lt": anchor["_id"]}},
        ]
    found = await (
        messages.find(
            query, {"visualization.title": 1, "visualization_parent_id": 1, "created_at": 1}
        )
        .sort([("created_at", -1), ("_id", -1)])
        .limit(limit + 1)
        .to_list()
    )
    return {
        "items": [
            {
                "id": str(item["_id"]),
                "title": item["visualization"].get("title", "Document view"),
                "parent_id": item.get("visualization_parent_id"),
                "created_at": iso(item["created_at"]),
            }
            for item in found[:limit]
        ],
        "has_more": len(found) > limit,
    }


@router.get("/messages/{message_id}/visualization")
async def read_visual(message_id: str, user: CurrentUser) -> dict:
    message, room = await service.owned_message(message_id, user)
    visual = message.get("visualization")
    if visual and visual.get("activities"):
        sources = message.get("visualization_sources", [])
        if await service.active_sources(message, room) != sources:
            visual = {**visual, "activities": [], "read_only": True}
            message = {**message, "visualization": visual}
    return await service.representation(message)


@router.patch("/messages/{message_id}/visualization")
async def update_view(message_id: str, body: ViewUpdate, user: CurrentUser) -> dict:
    message, room = await service.owned_message(message_id, user)
    visual = message.get("visualization")
    if not visual or body.activity_id not in {item["id"] for item in visual.get("activities", [])}:
        raise ApiError(404, "NOT_FOUND", "The interactive view does not exist.")
    if await service.active_sources(message, room) != message.get("visualization_sources", []):
        raise ApiError(409, "SOURCES_CHANGED", "The view contains inactive document evidence.")
    if visual["revision"] != body.revision:
        raise ApiError(409, "VISUALIZATION_CHANGED", "The view changed. Reload it before editing.")
    view = {
        **visual["view"],
        "state": {**visual["view"].get("state", {}), body.activity_id: body.state},
    }
    saved = {**visual, "view": view, "revision": body.revision + 1, "updated_at": iso(now())}
    result = await messages.update_one(
        {"_id": message["_id"], "user_id": user["_id"], "visualization.revision": body.revision},
        {
            "$set": {
                f"visualization.{key}": saved[key] for key in ("view", "revision", "updated_at")
            }
        },
    )
    if not result.modified_count:
        raise ApiError(409, "VISUALIZATION_CHANGED", "The view changed. Reload it before editing.")
    return {"id": message_id, **{key: saved[key] for key in ("view", "revision", "updated_at")}}
