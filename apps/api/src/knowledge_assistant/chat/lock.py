"""One answer per chatroom at a time: a renewable Redis lease that its answer holds."""

import asyncio
import contextvars
import secrets
from collections.abc import Awaitable

from bson import ObjectId

from knowledge_assistant.clients.redis import redis

# The answer that holds the lock extends it every third of this; a lock left by a crash expires.
LOCK_SECONDS = 60


# Each touches the lock only for the answer whose token it holds.
EXTEND_LOCK = """if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('expire', KEYS[1], ARGV[2]) end return 0"""


RELEASE_LOCK = """if redis.call('get', KEYS[1]) == ARGV[1] then
  return redis.call('del', KEYS[1]) end return 0"""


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
