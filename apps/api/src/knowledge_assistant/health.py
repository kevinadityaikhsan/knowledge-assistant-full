"""Liveness and readiness endpoints."""

import asyncio
from collections.abc import Awaitable, Callable

import httpx
from fastapi import APIRouter
from fastapi.responses import JSONResponse

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.decisions import TASKS as DECISION_TASKS
from knowledge_assistant.clients.llm import ALIASES
from knowledge_assistant.clients.mongo import db
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.settings import settings

router = APIRouter(tags=["health"])


async def _http_ok(url: str, headers: dict | None = None) -> None:
    async with httpx.AsyncClient(timeout=5) as client:
        (await client.get(url, headers=headers)).raise_for_status()


async def _litellm_ready() -> None:
    """LiteLLM serves every alias the app calls, without calling a model."""
    async with httpx.AsyncClient(timeout=5) as client:
        response = await client.get(
            f"{settings.litellm_url}/v1/models",
            headers={"Authorization": f"Bearer {settings.litellm_api_key}"},
        )
        response.raise_for_status()
        served = {model["id"] for model in response.json().get("data", [])}
        if not {*ALIASES, *DECISION_TASKS} <= served:
            raise RuntimeError("LiteLLM aliases are missing")


CHECKS: dict[str, Callable[[], Awaitable[object]]] = {
    "ui_mcp": lambda: _http_ok(settings.ui_mcp_url.removesuffix("/mcp") + "/health"),
    "mem0": lambda: _http_ok(f"{settings.mem0_url}/health/ready"),
    "mongodb": lambda: db.command("ping"),
    "neo4j": driver.verify_connectivity,
    "redis": redis.ping,
    "storage": lambda: asyncio.to_thread(storage.s3.head_bucket, Bucket=settings.s3_bucket),
    "litellm": _litellm_ready,
    "embedding": lambda: _http_ok(f"{settings.embedding_url}/health"),
    "gotenberg": lambda: _http_ok(f"{settings.gotenberg_url}/health"),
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
