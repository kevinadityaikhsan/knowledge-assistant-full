"""How much the assistant is used, how often it can answer, and which documents answers rest on."""

from datetime import datetime, timedelta

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents, messages
from knowledge_assistant.shared.time import JAKARTA, jakarta_day_start, now

TOP_DOCUMENTS = 8
# MongoDB takes the offset without its UTC prefix.
OFFSET = str(JAKARTA).removeprefix("UTC")


def _count(condition: dict) -> dict:
    return {"$sum": {"$cond": [condition, 1, 0]}}


def _level(name: str) -> dict:
    return _count({"$eq": ["$coverage.level", name]})


COUNTS = {
    "questions": {"$sum": 1},
    "full": _level("full"),
    "partial": _level("partial"),
    "none": _level("none"),
}


def _match(since: datetime, until: datetime, space_id: str | None) -> dict:
    # Small talk and refused requests say nothing about what the documents cover.
    match: dict = {
        "role": "assistant",
        "status": "completed",
        "created_at": {"$gte": since, "$lt": until},
    }
    return match | ({"space_ids": space_id} if space_id else {})


async def _totals(match: dict) -> dict:
    """Questions and the people who asked them, with how far answers covered them."""
    group = {
        "_id": None,
        **COUNTS,
        "people": {"$addToSet": "$user_id"},
        "helpful": _count({"$eq": ["$feedback.rating", "up"]}),
        "unhelpful": _count({"$eq": ["$feedback.rating", "down"]}),
    }
    found = await (await messages.aggregate([{"$match": match}, {"$group": group}])).to_list()
    row = found[0] if found else dict.fromkeys(group, 0) | {"people": []}
    return {key: value for key, value in row.items() if key != "_id"} | {
        "people": len(row["people"])
    }


async def _daily(match: dict, since: datetime, days: int) -> list[dict]:
    """Every day of the period in order, also those without a question."""
    day = {"$dateToString": {"date": "$created_at", "format": "%Y-%m-%d", "timezone": OFFSET}}
    pipeline = [{"$match": match}, {"$group": {"_id": day, **COUNTS}}]
    found = {row.pop("_id"): row async for row in await messages.aggregate(pipeline)}
    first = since.astimezone(JAKARTA).date()
    dates = [str(first + timedelta(days=offset)) for offset in range(days)]
    return [{"date": date, **found.get(date, dict.fromkeys(COUNTS, 0))} for date in dates]


async def _documents(match: dict, space_id: str | None) -> tuple[list[dict], list[dict]]:
    """The active documents answers cited most, and those no answer cited."""
    cited = {"$setUnion": [{"$ifNull": ["$citations.document_id", []]}, []]}
    pipeline = [
        {"$match": match},
        {"$project": {"cited": cited}},
        {"$unwind": "$cited"},
        {"$group": {"_id": "$cited", "answers": {"$sum": 1}}},
    ]
    answers = {row["_id"]: row["answers"] async for row in await messages.aggregate(pipeline)}
    query = {"status": "indexed"} | ({"space_id": space_id} if space_id else {})
    active = await documents.find(query, {"filename": 1}).sort("filename", 1).to_list()
    rows = [
        {
            "id": str(doc["_id"]),
            "filename": doc["filename"],
            "answers": answers.get(str(doc["_id"]), 0),
        }
        for doc in active
    ]
    used = sorted((row for row in rows if row["answers"]), key=lambda row: -row["answers"])
    return used[:TOP_DOCUMENTS], [row for row in rows if not row["answers"]]


async def usage(days: int, space_id: str | None) -> dict:
    """The last days up to now beside the same number of days before them."""
    since = jakarta_day_start() - timedelta(days=days - 1)
    current = _match(since, now(), space_id)
    used, unused = await _documents(current, space_id)
    return {
        **await _totals(current),
        "previous": await _totals(_match(since - timedelta(days=days), since, space_id)),
        "daily": await _daily(current, since, days),
        "documents": used,
        "unused_documents": unused,
    }


async def set_done(message_ids: list[ObjectId], done: bool) -> int:
    """Takes answers off the to-do list, or puts them back."""
    change = {"$set": {"reviewed": True}} if done else {"$unset": {"reviewed": ""}}
    found = {"_id": {"$in": message_ids}, "role": "assistant"}
    return (await messages.update_many(found, change)).matched_count
