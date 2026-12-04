"""Anonymous usage, knowledge gaps, answer feedback and possible policy conflicts for admins."""

from datetime import timedelta
from typing import Annotated, Literal

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Query
from pydantic import BaseModel, Field, StringConstraints

from knowledge_assistant.auth.deps import AdminUser
from knowledge_assistant.clients.mongo import conflicts, documents, messages
from knowledge_assistant.documents.citations import citation_out, document_statuses
from knowledge_assistant.insights import usage
from knowledge_assistant.shared.errors import not_found
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.spaces.catalog import SpaceId
from knowledge_assistant.spaces.questions import normalise

router = APIRouter(prefix="/insights", tags=["insights"])

SCANNED = 500
QUESTION_FIELDS = {"standalone": 1, "question": 1, "created_at": 1, "space_ids": 1}
Days = Annotated[int, Query(ge=1, le=365)]


def _since(days: int, space_id: str | None, timestamp: str = "created_at") -> dict:
    match: dict = {"role": "assistant", timestamp: {"$gte": now() - timedelta(days=days)}}
    if space_id:
        match["space_ids"] = space_id
    return match


def _question(message: dict) -> str:
    """The question an answer saved, as the analysis rewrote it to stand on its own if it did."""
    return message.get("standalone") or message.get("question") or ""


@router.get("/usage")
async def read_usage(_: AdminUser, space_id: SpaceId | None = None, days: Days = 30) -> dict:
    """How many people ask how much, how often answers cover it, and from which documents."""
    return await usage.usage(days, space_id)


class Review(BaseModel):
    message_ids: list[Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{24}$")]] = Field(
        min_length=1, max_length=SCANNED
    )
    done: bool


@router.post("/reviewed", status_code=204)
async def review_answers(body: Review, _: AdminUser) -> None:
    """Takes answers off the gaps and feedback to look at, or puts them back."""
    if not await usage.set_done([ObjectId(i) for i in body.message_ids], body.done):
        raise not_found()


@router.get("/gaps")
async def knowledge_gaps(
    _: AdminUser, space_id: SpaceId | None = None, days: Days = 30, done: bool = False
) -> list[dict]:
    """What people asked for and the documents lack, the most asked first."""
    match = _since(days, space_id) | {
        "coverage.documents_lack_it": True,
        "reviewed": True if done else {"$ne": True},
    }
    found = (
        await messages.find(match, {**QUESTION_FIELDS, "coverage": 1, "user_id": 1})
        .sort("created_at", -1)
        .limit(SCANNED)
        .to_list()
    )
    groups: dict[str, list[dict]] = {}
    for message in found:
        groups.setdefault(normalise(message["coverage"]["missing"]), []).append(message)
    ranked = sorted(groups.values(), key=len, reverse=True)
    return [
        {
            "missing": group[0]["coverage"]["missing"],
            "questions": list(dict.fromkeys(map(_question, group))),
            "count": len(group),
            "people": len({message["user_id"] for message in group}),
            "space_ids": sorted({space for message in group for space in message["space_ids"]}),
            "last_at": iso(group[0]["created_at"]),
            "message_ids": [str(message["_id"]) for message in group],
        }
        for group in ranked
    ]


@router.get("/feedback")
async def rated_answers(
    _: AdminUser,
    rating: Literal["up", "down"] = "down",
    space_id: SpaceId | None = None,
    days: Days = 30,
    done: bool = False,
) -> list[dict]:
    """Answers with the selected rating, newest feedback first, without account identities."""
    match = _since(days, space_id, "feedback.at") | {
        "feedback.rating": rating,
        "reviewed": True if done else {"$ne": True},
    }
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
            "question": _question(message),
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
