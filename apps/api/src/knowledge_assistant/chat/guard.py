"""Message guard that runs before any LLM call: format rules and repeated requests."""

import hashlib

from bson import ObjectId

from knowledge_assistant.clients.redis import redis

MAX_CHARS = 2000
# Answers to the same request within the window; the next arrival gets the canned reply.
REPEAT_LIMIT = 2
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


def variant(
    effort_override: str | None, visualization_requested: bool, scope: list[str], view: str
) -> str:
    """The request options, the chat's scope and the selected view; a question asked again with
    any of them changed counts apart."""
    output = "view" if visualization_requested else "text"
    return f"{effort_override or 'auto'}:{output}:{view}:{','.join(sorted(scope))}"


def _key(chatroom_id: ObjectId, text: str, variant: str) -> str:
    digest = hashlib.sha1(f"{variant}:{' '.join(text.lower().split())}".encode()).hexdigest()
    return f"guard:{chatroom_id}:{digest}"


async def repeat_problem(chatroom_id: ObjectId, text: str, variant: str) -> str | None:
    """Returns the canned reply once the same request was answered REPEAT_LIMIT times within the
    window."""
    count = await redis.get(_key(chatroom_id, text, variant))
    return REPEATED_REPLY if count is not None and int(count) >= REPEAT_LIMIT else None


async def record_answer(chatroom_id: ObjectId, text: str, variant: str) -> None:
    """Counts a request the model answered or refused; a failed attempt stays uncounted."""
    key = _key(chatroom_id, text, variant)
    async with redis.pipeline(transaction=True) as pipe:
        await pipe.incr(key).expire(key, REPEAT_WINDOW_SECONDS, nx=True).execute()
