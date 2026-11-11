"""Superset configuration. Environment-specific values come from environment variables.

SUPERSET_SECRET_KEY is read by Superset directly.
"""

import os


def _env_bool(name: str, default: bool = False) -> bool:
    return os.environ.get(name, str(default)).lower() == "true"


SQLALCHEMY_DATABASE_URI = os.environ["DATABASE_URL"]

REDIS_URL = os.environ["REDIS_URL"]
_redis_cache = {"CACHE_TYPE": "RedisCache", "CACHE_REDIS_URL": REDIS_URL}

# Metadata cache.
CACHE_CONFIG = {
    **_redis_cache,
    "CACHE_KEY_PREFIX": "superset_",
    "CACHE_DEFAULT_TIMEOUT": 300,
}

# Chart query results. Default 10 minutes; override per chart or dataset in the UI.
DATA_CACHE_CONFIG = {
    **_redis_cache,
    "CACHE_KEY_PREFIX": "superset_data_",
    "CACHE_DEFAULT_TIMEOUT": 600,
}

# Login rate limiting, shared across all Superset processes.
RATELIMIT_STORAGE_URI = REDIS_URL

# Enable when running behind a load balancer or reverse proxy that sets X-Forwarded-* headers.
ENABLE_PROXY_FIX = _env_bool("ENABLE_PROXY_FIX")

# Enable when Superset is served over HTTPS.
SESSION_COOKIE_SECURE = _env_bool("SESSION_COOKIE_SECURE")
