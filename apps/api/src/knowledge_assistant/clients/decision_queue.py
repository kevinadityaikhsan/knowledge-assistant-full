"""First come, first served turns for Jev calls, within the account's limits, shared in Redis."""

import asyncio
import json
from contextlib import suppress
from dataclasses import dataclass
from uuid import uuid4

from redis.exceptions import RedisError

from knowledge_assistant.clients.redis import redis

# The account's limits at TypeSafe, which chat and indexing share.
REQUESTS_PER_SECOND = 80
TOKENS_PER_SECOND = 100_000
CHARS_PER_TOKEN = 3
# Seconds of work each task may put ahead of now, so indexing waits while chat has calls.
HEADROOM = {"decide": 1.0, "decide_indexing": 0.0}
# Added to an indexing call's number, so every waiting chat call goes first.
AFTER_CHAT = 10**12
# A caller asks at least once a second, so one silent for longer has ended.
ASK_SECONDS = 1
GONE_SECONDS = 5

NUMBERS, WAITING, SEEN, FREE = (
    f"jev-queue:{name}" for name in ("numbers", "waiting", "seen", "free")
)
# Gives the first in line a turn when the limits have room, or returns the seconds until it may.
TAKE_TURN = """local time = redis.call('TIME')
local now = time[1] + time[2] / 1000000
for _, id in ipairs(redis.call('ZRANGEBYSCORE', KEYS[2], '-inf', now - ARGV[5])) do
  redis.call('ZREM', KEYS[1], id)
  redis.call('ZREM', KEYS[2], id)
end
redis.call('ZADD', KEYS[1], ARGV[2], ARGV[1])
redis.call('ZADD', KEYS[2], now, ARGV[1])
local free = math.max(now, tonumber(redis.call('GET', KEYS[3]) or 0))
local ahead = redis.call('ZRANK', KEYS[1], ARGV[1])
local wait = math.max(free - now - ARGV[4], 0)
if ahead > 0 or wait > 0 then return tostring(wait + (ahead + 1) / ARGV[6]) end
redis.call('ZREM', KEYS[1], ARGV[1])
redis.call('ZREM', KEYS[2], ARGV[1])
redis.call('SET', KEYS[3], string.format('%.6f', free + ARGV[3]), 'EX', 60)
return '0'"""
PAUSE = """local time = redis.call('TIME')
local now = time[1] + time[2] / 1000000
local free = math.max(now + ARGV[1], tonumber(redis.call('GET', KEYS[1]) or 0))
redis.call('SET', KEYS[1], string.format('%.6f', free), 'EX', 60)"""


@dataclass(frozen=True)
class Place:
    """A call's place in line, which it keeps when it has to ask again."""

    id: str
    number: int


async def join(task: str) -> Place:
    number = await redis.incr(NUMBERS)
    return Place(uuid4().hex, number + (AFTER_CHAT if task == "decide_indexing" else 0))


async def turn(place: Place, payload: dict) -> None:
    """Waits for the call's turn."""
    tokens = len(json.dumps(payload)) / CHARS_PER_TOKEN
    seconds = max(1 / REQUESTS_PER_SECOND, tokens / TOKENS_PER_SECOND)
    keys = (WAITING, SEEN, FREE)
    rules = (seconds, HEADROOM[payload["model"]], GONE_SECONDS, REQUESTS_PER_SECOND)
    try:
        while wait := float(
            await redis.eval(TAKE_TURN, len(keys), *keys, place.id, place.number, *rules)
        ):
            await asyncio.sleep(min(wait, ASK_SECONDS))
    except BaseException:
        # A caller that stops waiting frees its place at once.
        with suppress(RedisError):
            await redis.zrem(WAITING, place.id)
        raise


async def pause(seconds: float) -> None:
    """Holds every call back after the provider refuses one for exceeding its limits."""
    with suppress(RedisError):
        await redis.eval(PAUSE, 1, FREE, seconds + max(HEADROOM.values()))
