"""Fixed-window rate limits counted in Redis, shared by every api process."""

import time

from fastapi import Request

from knowledge_assistant.clients.redis import redis
from knowledge_assistant.metrics import RATE_LIMITED
from knowledge_assistant.shared.errors import ApiError


def client(request: Request) -> str:
    """The caller's address, which NGINX sets as X-Forwarded-For.

    shortcut: callers of the loopback API port set this header themselves; a deployment that
    publishes the API port beyond NGINX accepts the header from the trusted proxy alone.
    """
    return request.headers.get("x-forwarded-for") or getattr(request.client, "host", "unknown")


async def hit(scope: str, key: str, limit: int, window_seconds: int) -> None:
    """Counts one request for `key` and raises 429 once the window holds more than `limit`."""
    now = int(time.time())
    bucket = f"rl:{scope}:{key}:{now // window_seconds}"
    async with redis.pipeline(transaction=True) as pipe:
        count, _ = await pipe.incr(bucket).expire(bucket, window_seconds, nx=True).execute()
    if count > limit:
        RATE_LIMITED.labels(scope=scope).inc()
        retry_after = window_seconds - now % window_seconds
        raise ApiError(
            429,
            "RATE_LIMITED",
            f"Too many requests. Try again in {retry_after} seconds.",
            headers={"Retry-After": str(retry_after)},
        )
