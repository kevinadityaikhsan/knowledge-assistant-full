"""Redis client for rate limits, locks and the message guard."""

import redis as blocking
from redis.asyncio import BlockingConnectionPool, Redis

from knowledge_assistant.settings import settings

# Callers wait for a free connection, as a busy moment needs more than the pool holds.
redis: Redis = Redis.from_pool(
    BlockingConnectionPool.from_url(settings.redis_url, decode_responses=True)
)
# Saved-memory threads, which run without an event loop, take their model turns through this one.
blocking_redis: blocking.Redis = blocking.Redis.from_url(settings.redis_url, decode_responses=True)
