"""Redis client for rate limits, locks and the message guard."""

from redis.asyncio import Redis

from knowledge_assistant.settings import settings

redis: Redis = Redis.from_url(settings.redis_url, decode_responses=True)
