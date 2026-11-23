"""Owner-scoped visual persistence, document eligibility and view revisions."""

from bson import ObjectId
from bson.errors import InvalidId

from knowledge_assistant.clients.mongo import chatrooms, documents, messages
from knowledge_assistant.documents.citations import citation_out, document_statuses
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.visualizations.generate import visual_citations


async def owned_message(
    message_id: str, user: dict, *, with_sources: bool = True
) -> tuple[dict, dict]:
    try:
        message = await messages.find_one(
            {
                "_id": ObjectId(message_id),
                "user_id": user["_id"],
                "role": "assistant",
                "status": "completed",
            },
            None if with_sources else {"visualization_sources": 0},
        )
    except InvalidId:
        message = None
    if message is None:
        raise not_found()
    # The message's chat must still be the owner's: a deleted chat's views are gone with it.
    room = await chatrooms.find_one(
        {"_id": message["chatroom_id"], "user_id": user["_id"], "deleted_at": None}
    )
    if room is None:
        raise not_found()
    return message, room


async def active_sources(message: dict, room: dict) -> list[dict]:
    sources = message.get("visualization_sources", [])
    query = {
        "_id": {"$in": [ObjectId(s["document_id"]) for s in sources]},
        "status": "indexed",
        "space_id": {"$in": room["space_ids"]},
    }
    if scope := room.get("documents"):
        query["_id"]["$in"] = [ObjectId(d["id"]) for d in scope]
    active = {str(d["_id"]) for d in await documents.find(query, {"_id": 1}).to_list()}
    return [source for source in sources if source["document_id"] in active]


async def context(
    room: dict, user: dict, target: str | None, activity_id: str | None = None
) -> dict | None:
    room_id = ObjectId(str(room["_id"]))
    if target:
        message, owner_room = await owned_message(target, user)
        if owner_room["_id"] != room_id:
            raise not_found()
    else:
        message = await messages.find_one(
            {
                "chatroom_id": room_id,
                "user_id": user["_id"],
                "role": "assistant",
                "status": "completed",
                "visualization.activities": {"$exists": True},
            },
            sort=[("created_at", -1), ("_id", -1)],
        )
    if message is None or not message.get("visualization", {}).get("activities"):
        return None
    sources = await active_sources(message, room)
    if sources != message.get("visualization_sources", []):
        if target:
            raise ApiError(409, "SOURCES_CHANGED", "The view contains inactive document evidence.")
        return None
    visual = message["visualization"]
    if activity_id:
        selected = [item for item in visual.get("activities", []) if item["id"] == activity_id]
        if not selected:
            raise not_found()
        visual = {
            **visual,
            "activities": selected,
            "view": {
                "state": {activity_id: visual.get("view", {}).get("state", {}).get(activity_id, {})}
            },
        }
    return {
        "id": str(message["_id"]),
        "root_id": message["visualization_root_id"],
        "visualization": visual,
        "sources": sources,
    }


def stored(visual: dict, sources: list[dict], revision: int = 1) -> dict:
    return {
        **visual,
        "revision": revision,
        "updated_at": iso(now()),
        "citations": visual_citations(sources),
    }


async def representation(message: dict) -> dict:
    visual = message.get("visualization")
    if visual is None or "activities" not in visual:
        raise not_found()
    statuses = await document_statuses([{"citations": visual["citations"]}])
    eligible = all(statuses.get(c["document_id"]) == "indexed" for c in visual["citations"])
    return {
        **visual,
        "title": visual.get("title", "Document view"),
        "activities": visual.get("activities", []) if eligible else [],
        "read_only": visual.get("read_only", False) or not eligible,
        "id": str(message["_id"]),
        "citations": [
            citation_out(c, statuses.get(c["document_id"], "deleted")) for c in visual["citations"]
        ],
    }
