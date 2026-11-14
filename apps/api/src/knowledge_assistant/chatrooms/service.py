"""Chatroom ownership, persistence and the one-answer-at-a-time lock."""

import asyncio
import contextvars
import secrets
from collections.abc import Awaitable

from bson import ObjectId
from bson.errors import InvalidId

from knowledge_assistant.chat.memory import empty_memory
from knowledge_assistant.chatrooms.sections import current_section
from knowledge_assistant.clients.mongo import chatrooms, documents, messages
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.shared.errors import not_found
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
    return {**chatroom, "section_id": current_section(chatroom, user)}


async def create_chatroom(
    user: dict, title: str | None, space_ids: list[str], scope: list[dict] | None = None
) -> dict:
    """`scope` limits answers to some documents: their ids and filenames."""
    title = title.strip() if title else ""
    chatroom = {
        "user_id": user["_id"],
        "title": title or DEFAULT_TITLE,
        "title_source": "user" if title else "auto",
        "space_ids": space_ids,
        "documents": scope or [],
        "memory": empty_memory(),
        "usage": zero_usage(),
        "created_at": now(),
        "updated_at": now(),
        "last_message_at": None,
        "deleted_at": None,
        "section_id": None,
    }
    result = await chatrooms.insert_one(chatroom)
    return {**chatroom, "_id": result.inserted_id}


async def delete_chatroom(chatroom: dict) -> None:
    """Hides the owned chat while retaining its transcript and usage."""
    await chatrooms.update_one(
        {"_id": chatroom["_id"], "user_id": chatroom["user_id"], "deleted_at": None},
        {"$set": {"deleted_at": now()}},
    )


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
        if not await redis.eval(EXTEND_LOCK, 1, f"chat-lock:{chatroom_id}", token, LOCK_SECONDS):
            raise RuntimeError("The answer lock was lost.")


async def release_answer_lock(chatroom_id: ObjectId, token: str) -> None:
    await redis.eval(RELEASE_LOCK, 1, f"chat-lock:{chatroom_id}", token)


async def while_locked[T](
    work: Awaitable[T], keeper: asyncio.Task[None], context: contextvars.Context | None = None
) -> T:
    pending = (
        asyncio.ensure_future(work)
        if context is None
        else asyncio.create_task(work, context=context)
    )
    try:
        if not keeper.done():
            await asyncio.wait((pending, keeper), return_when=asyncio.FIRST_COMPLETED)
        if keeper.done():
            await keeper
            raise RuntimeError("Answer lock renewal stopped.")
        return pending.result()
    finally:
        pending.cancel()
        await asyncio.gather(pending, return_exceptions=True)
