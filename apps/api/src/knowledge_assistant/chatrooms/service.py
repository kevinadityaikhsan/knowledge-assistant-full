"""Chatroom ownership, quota and the one-answer-at-a-time lock."""

import asyncio
import secrets

from bson import ObjectId
from bson.errors import InvalidId

from knowledge_assistant.chat.memory import empty_memory
from knowledge_assistant.clients.mongo import chatrooms, documents, messages, users
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.pricing import zero_usage

DEFAULT_TITLE = "New chat"
# The answer that holds the lock extends it every third of this; a lock left by a crash expires.
LOCK_SECONDS = 60
# Each touches the lock only for the answer whose token it holds.
EXTEND_LOCK = """if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('expire', KEYS[1], ARGV[2]) end return 0"""
RELEASE_LOCK = """if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1]) end return 0"""


async def get_owned_chatroom(chatroom_id: str, user: dict) -> dict:
    try:
        chatroom = await chatrooms.find_one(
            {"_id": ObjectId(chatroom_id), "user_id": user["_id"], "deleted_at": None}
        )
    except InvalidId:
        chatroom = None
    if chatroom is None:
        raise not_found()
    return chatroom


async def create_chatroom(
    user: dict, title: str | None, space_ids: list[str], scope: list[dict] | None = None
) -> dict:
    """`scope` limits answers to some documents: their ids and filenames."""
    if not await _reserve_slot(user["_id"]):
        # A request that stopped halfway can leave the count off, so it is checked before a no.
        active = await chatrooms.count_documents({"user_id": user["_id"], "deleted_at": None})
        await users.update_one({"_id": user["_id"]}, {"$set": {"chatroom_count": active}})
        if not await _reserve_slot(user["_id"]):
            raise ApiError(
                409,
                "CHATROOM_QUOTA_EXCEEDED",
                f"You already have {settings.max_chatrooms} active chatrooms.",
                {"max_chatrooms": settings.max_chatrooms},
            )
    chatroom = {
        "user_id": user["_id"],
        "title": (title or DEFAULT_TITLE).strip(),
        "title_source": "user" if title else "auto",
        "space_ids": space_ids,
        "documents": scope or [],
        "memory": empty_memory(),
        "usage": zero_usage(),
        "created_at": now(),
        "updated_at": now(),
        "last_message_at": None,
        "deleted_at": None,
    }
    try:
        result = await chatrooms.insert_one(chatroom)
    except Exception:
        await users.update_one({"_id": user["_id"]}, {"$inc": {"chatroom_count": -1}})
        raise
    return {**chatroom, "_id": result.inserted_id}


async def _reserve_slot(user_id: ObjectId) -> bool:
    reserved = await users.update_one(
        {"_id": user_id, "chatroom_count": {"$lt": settings.max_chatrooms}},
        {"$inc": {"chatroom_count": 1}},
    )
    return reserved.matched_count == 1


async def delete_chatroom(chatroom: dict) -> None:
    """Frees the chatroom's slot once, however many requests delete it."""
    deleted = await chatrooms.update_one(
        {"_id": chatroom["_id"], "deleted_at": None}, {"$set": {"deleted_at": now()}}
    )
    if deleted.modified_count:
        await users.update_one({"_id": chatroom["user_id"]}, {"$inc": {"chatroom_count": -1}})


async def document_statuses(found: list[dict]) -> dict[str, str]:
    """The current status of every document the answers in `found` cite."""
    ids = {c["document_id"] for m in found for c in m.get("citations", [])}
    if not ids:
        return {}
    cursor = documents.find({"_id": {"$in": [ObjectId(i) for i in ids]}}, {"status": 1})
    return {str(d["_id"]): d["status"] for d in await cursor.to_list()}


async def chat_language(user_id: ObjectId) -> str:
    """The language of the user's latest answer; English before their first question."""
    latest = await messages.find_one(
        {"user_id": user_id, "role": "assistant"},
        {"language": 1},
        sort=[("created_at", -1)],
    )
    return latest["language"] if latest else "en"


async def acquire_answer_lock(chatroom_id: ObjectId) -> str | None:
    """The token that holds the chatroom's answer lock, or None while another answer holds it."""
    token = secrets.token_hex(8)
    taken = await redis.set(f"chat-lock:{chatroom_id}", token, nx=True, ex=LOCK_SECONDS)
    return token if taken else None


async def keep_answer_lock(chatroom_id: ObjectId, token: str) -> None:
    """Extends the lock while its answer is written, so a slow answer keeps it."""
    while True:
        await asyncio.sleep(LOCK_SECONDS / 3)
        await redis.eval(EXTEND_LOCK, 1, f"chat-lock:{chatroom_id}", token, LOCK_SECONDS)


async def release_answer_lock(chatroom_id: ObjectId, token: str) -> None:
    await redis.eval(RELEASE_LOCK, 1, f"chat-lock:{chatroom_id}", token)
