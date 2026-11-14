"""Anonymous knowledge gaps, answer feedback and possible policy conflicts for admins."""

from datetime import timedelta
from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query

from knowledge_assistant.auth.deps import AdminUser
from knowledge_assistant.chatrooms.service import document_statuses
from knowledge_assistant.chatrooms.views import citation_out
from knowledge_assistant.clients.mongo import conflicts, documents, messages
from knowledge_assistant.shared.errors import not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.spaces.catalog import SpaceId
from knowledge_assistant.spaces.questions import normalise

router = APIRouter(prefix="/insights", tags=["insights"])

SCANNED = 500
QUESTION_FIELDS = {
    "standalone": 1,
    "question": 1,
    "chatroom_id": 1,
    "created_at": 1,
    "space_ids": 1,
}
# Gaps the documents could fill come first; questions outside the spaces last.
KIND_ORDER = {"none": 0, "partial": 1, "outside": 2}
Days = Annotated[int, Query(ge=1, le=365)]


def _since(days: int, space_id: str | None, timestamp: str = "created_at") -> dict:
    match: dict = {"role": "assistant", timestamp: {"$gte": now() - timedelta(days=days)}}
    if space_id:
        match["space_ids"] = space_id
    return match


async def _question(message: dict) -> str:
    """Use the saved question, or find the preceding user message when it is absent."""
    if message.get("standalone") or message.get("question"):
        return message.get("standalone") or message["question"]
    asked = await messages.find_one(
        {
            "chatroom_id": message["chatroom_id"],
            "role": "user",
            "$or": [
                {"created_at": {"$lt": message["created_at"]}},
                {"created_at": message["created_at"], "_id": {"$lt": message["_id"]}},
            ],
        },
        {"content": 1},
        sort=[("created_at", -1), ("_id", -1)],
    )
    return asked["content"] if asked else ""


def _gap_kind(message: dict) -> str:
    if message["status"] == "refused":
        return "outside"
    return message["coverage"]["level"]


@router.get("/gaps")
async def knowledge_gaps(
    _: AdminUser, space_id: SpaceId | None = None, days: Days = 30
) -> list[dict]:
    """Questions the documents covered in part or not at all, and questions outside the spaces;
    a question asked again counts once more, the most asked first."""
    match = _since(days, space_id) | {
        "$or": [{"coverage.level": {"$in": ["partial", "none"]}}, {"status": "refused"}],
        "guarded": {"$ne": True},
    }
    found = (
        await messages.find(match, {**QUESTION_FIELDS, "status": 1, "coverage": 1})
        .sort("created_at", -1)
        .limit(SCANNED)
        .to_list()
    )
    groups: dict[str, dict] = {}
    for message in found:
        question = await _question(message)
        if not normalise(question):
            continue
        group = groups.setdefault(
            normalise(question),
            {
                "question": question,
                "kind": _gap_kind(message),
                "missing": (message.get("coverage") or {}).get("missing"),
                "space_ids": set(),
                "count": 0,
                "last_at": message["created_at"],
            },
        )
        group["count"] += 1
        group["space_ids"].update(message["space_ids"])
    ranked = sorted(
        groups.values(),
        key=lambda group: (
            KIND_ORDER[group["kind"]],
            -group["count"],
            -group["last_at"].timestamp(),
        ),
    )
    return [
        {**group, "space_ids": sorted(group["space_ids"]), "last_at": iso(group["last_at"])}
        for group in ranked
    ]


@router.get("/feedback")
async def rated_answers(
    _: AdminUser,
    rating: Literal["up", "down"] = "down",
    space_id: SpaceId | None = None,
    days: Days = 30,
) -> list[dict]:
    """Answers with the selected rating, newest feedback first, without account identities."""
    match = _since(days, space_id, "feedback.at") | {"feedback.rating": rating}
    found = (
        await messages.find(match, {**QUESTION_FIELDS, "content": 1, "citations": 1, "feedback": 1})
        .sort("feedback.at", -1)
        .limit(SCANNED)
        .to_list()
    )
    statuses = await document_statuses(found)
    return [
        {
            "message_id": str(message["_id"]),
            "question": await _question(message),
            "answer": message["content"],
            "citations": [
                citation_out(c, statuses.get(c["document_id"], "deleted"))
                for c in message["citations"]
            ],
            "reason": message["feedback"].get("reason"),
            "comment": message["feedback"].get("comment"),
            "at": iso(message["feedback"]["at"]),
            "space_ids": message["space_ids"],
        }
        for message in found
    ]


def _conflict_out(conflict: dict) -> dict:
    return {
        "id": str(conflict["_id"]),
        "space_id": conflict["space_id"],
        "entity": conflict["entity"],
        "predicate": conflict["predicate"],
        "statements": conflict["statements"],
        "explanation": conflict["explanation"],
        "status": conflict["status"],
        "found_at": iso(conflict["found_at"]),
    }


@router.get("/conflicts")
async def list_conflicts(
    _: AdminUser,
    space_id: SpaceId | None = None,
    status: Literal["open", "dismissed"] = "open",
) -> list[dict]:
    """Possible conflicts between documents that are both active, newest first."""
    query: dict = {"status": status}
    if space_id:
        query["space_id"] = space_id
    indexed = await documents.find({"status": "indexed"}, {"_id": 1}).to_list()
    active = {str(document["_id"]) for document in indexed}
    found = await conflicts.find(query).sort("found_at", -1).to_list()
    return [_conflict_out(c) for c in found if set(c["document_ids"]) <= active]


async def _set_status(conflict_id: str, status: str, admin: dict) -> dict:
    try:
        key = ObjectId(conflict_id)
    except InvalidId:
        raise not_found() from None
    conflict = await conflicts.find_one_and_update(
        {"_id": key},
        {"$set": {"status": status, "reviewed_by": admin["name"], "reviewed_at": now()}},
        return_document=True,
    )
    if conflict is None:
        raise not_found()
    return _conflict_out(conflict)


@router.post("/conflicts/{conflict_id}/dismiss")
async def dismiss_conflict(conflict_id: str, admin: AdminUser) -> dict:
    return await _set_status(conflict_id, "dismissed", admin)


@router.post("/conflicts/{conflict_id}/reopen")
async def reopen_conflict(conflict_id: str, admin: AdminUser) -> dict:
    return await _set_status(conflict_id, "open", admin)
