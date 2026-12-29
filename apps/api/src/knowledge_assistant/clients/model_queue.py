"""First come, first served turns for model calls, within each account's limits, shared in Redis."""

import asyncio
import time
from contextlib import suppress
from dataclasses import dataclass
from uuid import uuid4

from redis.exceptions import RedisError

from knowledge_assistant.clients.redis import blocking_redis, redis

# Seconds of work a call someone waits on may put ahead of now, so background calls wait for it.
HEADROOM = 1.0
# Added to a background call's number, so every waiting call that someone waits on goes first.
AFTER_FOREGROUND = 10**12
# A caller asks at least once a second, so one silent for longer has ended.
ASK_SECONDS = 1
GONE_SECONDS = 5

NUMBERS = "model-queue:numbers"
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


@dataclass(frozen=True)
class Call:
    """A model call waiting for its turn, with its account's limits and its estimated size."""

    account: str
    tokens: float
    requests_per_second: float
    tokens_per_second: float
    background: bool

    def keys(self) -> tuple[str, str, str]:
        names = ("waiting", "seen", "free")
        waiting, seen, free = (f"model-queue:{self.account}:{name}" for name in names)
        return waiting, seen, free

    def rules(self, id: str, number: int) -> tuple:
        seconds = max(1 / self.requests_per_second, self.tokens / self.tokens_per_second)
        number += AFTER_FOREGROUND if self.background else 0
        headroom = 0.0 if self.background else HEADROOM
        return id, number, seconds, headroom, GONE_SECONDS, self.requests_per_second


async def wait(call: Call) -> None:
    """Waits for the call's turn."""
    id, keys = uuid4().hex, call.keys()
    try:
        rules = call.rules(id, await redis.incr(NUMBERS))
        while seconds := float(await redis.eval(TAKE_TURN, len(keys), *keys, *rules)):
            await asyncio.sleep(min(seconds, ASK_SECONDS))
    except BaseException:
        # A caller that stops waiting frees its place at once.
        with suppress(RedisError):
            await redis.zrem(keys[0], id)
        raise


def wait_blocking(call: Call) -> None:
    """Waits for the call's turn on a thread without an event loop."""
    id, keys = uuid4().hex, call.keys()
    try:
        rules = call.rules(id, blocking_redis.incr(NUMBERS))
        while seconds := float(blocking_redis.eval(TAKE_TURN, len(keys), *keys, *rules)):
            time.sleep(min(seconds, ASK_SECONDS))
    except BaseException:
        with suppress(RedisError):
            blocking_redis.zrem(keys[0], id)
        raise
