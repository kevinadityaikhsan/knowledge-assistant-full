"""Redis client for rate limits, locks and the message guard."""

from redis.asyncio import BlockingConnectionPool, Redis

from knowledge_assistant.settings import settings

# Callers wait for a free connection, as a busy moment needs more than the pool holds.
redis: Redis = Redis.from_pool(
    BlockingConnectionPool.from_url(settings.redis_url, decode_responses=True)
)
