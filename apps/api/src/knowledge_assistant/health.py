"""Liveness and readiness endpoints."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import db
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.settings import settings

router = APIRouter(tags=["health"])


async def _http_ok(url: str) -> None:
    async with httpx.AsyncClient(timeout=5) as client:
        (await client.get(url)).raise_for_status()


CHECKS: dict[str, Callable[[], Awaitable[object]]] = {
    "mongodb": lambda: db.command("ping"),
    "neo4j": driver.verify_connectivity,
    "redis": redis.ping,
    "storage": lambda: asyncio.to_thread(storage.s3.head_bucket, Bucket=settings.s3_bucket),
    "litellm": lambda: _http_ok(f"{settings.litellm_url}/health/liveliness"),
    "embedding": lambda: _http_ok(f"{settings.embedding_url}/health"),
}


async def _status(check: Callable[[], Awaitable[object]]) -> str:
    try:
        await asyncio.wait_for(check(), timeout=5)
        return "ok"
    except Exception:
        return "error"


@router.get("/health")
async def liveness() -> dict:
    return {"status": "ok"}


@router.get("/health/ready")
async def readiness() -> JSONResponse:
    results = await asyncio.gather(*(_status(check) for check in CHECKS.values()))
    checks = dict(zip(CHECKS, results, strict=True))
    healthy = all(result == "ok" for result in results)
    return JSONResponse(
        {"status": "ok" if healthy else "degraded", "checks": checks},
        status_code=200 if healthy else 503,
    )
