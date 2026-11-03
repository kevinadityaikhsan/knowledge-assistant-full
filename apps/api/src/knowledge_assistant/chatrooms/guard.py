"""Message guard that runs before any LLM call: format rules and repeated messages."""

import hashlib

from bson import ObjectId

from knowledge_assistant.clients.redis import redis

MAX_CHARS = 2000
REPEAT_LIMIT = 3
REPEAT_WINDOW_SECONDS = 600

UNCLEAR_REPLY = (
    "Please write a clear question of up to 2,000 characters.\n\n"
    "Mohon tulis pertanyaan yang jelas, maksimal 2.000 karakter."
)
REPEATED_REPLY = (
    "You've sent this question several times. Please rephrase it or ask something else.\n\n"
    "Pertanyaan ini sudah dikirim beberapa kali. Silakan ubah atau ajukan pertanyaan lain."
)


def format_problem(text: str) -> str | None:
    """Returns the canned reply when the text breaks a format rule, otherwise None."""
    stripped = text.strip()
    if not stripped or len(stripped) > MAX_CHARS or not any(c.isalnum() for c in stripped):
        return UNCLEAR_REPLY
    return None


async def repeat_problem(chatroom_id: ObjectId, text: str) -> str | None:
    """Returns the canned reply when the same text arrives REPEAT_LIMIT times within the window."""
    digest = hashlib.sha1(" ".join(text.lower().split()).encode()).hexdigest()
    key = f"guard:{chatroom_id}:{digest}"
    async with redis.pipeline(transaction=True) as pipe:
        count, _ = await pipe.incr(key).expire(key, REPEAT_WINDOW_SECONDS, nx=True).execute()
    return REPEATED_REPLY if count >= REPEAT_LIMIT else None
