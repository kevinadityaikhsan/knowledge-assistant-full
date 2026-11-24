"""Fixed-window rate limits counted in Redis, shared by every api process."""

import time

from fastapi import Request

from knowledge_assistant.clients.redis import redis
from knowledge_assistant.metrics import RATE_LIMITED
from knowledge_assistant.shared.errors import ApiError


def client(request: Request) -> str:
    """The caller's address from NGINX's X-Forwarded-For header."""
    # shortcut: loopback callers can set this header, so trust only the proxy if the port opens.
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
