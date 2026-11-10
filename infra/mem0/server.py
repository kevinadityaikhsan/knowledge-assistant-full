"""Mem0 REST dashboard and the application's single memory writer."""

from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from functools import wraps
from typing import Annotated
from uuid import UUID

import httpx
import main as upstream
from auth import require_admin
from bson import ObjectId
from fastapi import Depends, FastAPI
from fastapi.responses import Response
from fastapi.routing import APIRoute
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest

from knowledge_assistant import tracing
from knowledge_assistant.clients import mongo
from knowledge_assistant.personal_memory.internal import owner, router
from knowledge_assistant.personal_memory.router import MemoryBody
from knowledge_assistant.personal_memory.runtime import personal_memory
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, install_error_handlers, not_found


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if not settings.mem0_api_key:
        raise RuntimeError("MEM0_API_KEY must be set")
    await mongo.ensure_indexes()
    tracing.setup()
    await personal_memory.start()
    yield
    await personal_memory.stop()
    await mongo.client.close()


def serialized(endpoint: Callable) -> Callable:
    @wraps(endpoint)
    async def execute(**kwargs: object) -> object:
        return await personal_memory.call(endpoint, **kwargs)

    return execute


app = upstream.app
upstream.SKIPPED_REQUEST_LOG_PATHS.update({"/health", "/health/ready", "/metrics"})
app.router.lifespan_context = lifespan
install_error_handlers(app)
app.include_router(router)
READS = {"get_all_memories", "memory_history", "search_memories", "list_entities", "get_config"}
REPLACED = {
    "add_memory",
    "get_memory",
    "update_memory",
    "delete_memory",
    "delete_all_memories",
    "delete_entity",
    "reset_memory",
    "set_config",
    "generate_instructions",
    "list_bundled_providers",
}
for route in list(app.routes):
    if not isinstance(route, APIRoute):
        continue
    if route.name in READS:
        app.router.routes.remove(route)
        app.add_api_route(
            route.path,
            serialized(route.endpoint),
            methods=list(route.methods),
            dependencies=[Depends(require_admin)],
            response_model=route.response_model,
        )
    elif route.name in REPLACED:
        app.router.routes.remove(route)

Admin = Annotated[object, Depends(require_admin)]


@app.get("/configure/providers")
async def providers(_: Admin) -> dict:
    return {"llm": ["openai"], "embedder": ["shared-gemma"]}


async def record(memory_id: UUID) -> dict:
    result = await personal_memory.call(personal_memory.engine.get, str(memory_id))
    if result is None:
        raise not_found()
    return result


@app.get("/memories/{memory_id}")
async def read_memory(memory_id: UUID, _: Admin) -> dict:
    return await record(memory_id)


@app.put("/memories/{memory_id}")
async def edit_memory(memory_id: UUID, body: MemoryBody, _: Admin) -> dict:
    found = await record(memory_id)
    await personal_memory.edit(found["user_id"], str(memory_id), body.text)
    return {"message": "Memory updated successfully"}


@app.delete("/memories/{memory_id}")
async def delete_memory(memory_id: UUID, _: Admin) -> dict:
    found = await record(memory_id)
    await personal_memory.forget(found["user_id"], memory_id=str(memory_id))
    return {"message": "Memory deleted successfully"}


@app.delete("/memories")
async def delete_user_memories(user_id: str, _: Admin) -> dict:
    await forget_owner(user_id)
    return {"message": "Memories deleted"}


async def forget_owner(user_id: str) -> None:
    if not ObjectId.is_valid(user_id):
        raise not_found()
    await personal_memory.forget(str(ObjectId(user_id)))


@app.post("/memories")
async def add_memory(body: upstream.MemoryCreate, _: Admin) -> dict:
    if body.infer is not False or len(body.messages) != 1 or body.messages[0].role != "user":
        raise ApiError(
            409,
            "MANAGED_MEMORY",
            "Save one explicit fact with infer=false; chat handles automatic learning.",
        )
    user = await owner(body.user_id or "")
    text = body.messages[0].content.strip()
    if not 1 <= len(text) <= 500:
        raise ApiError(422, "VALIDATION_ERROR", "Memory text must contain 1 to 500 characters.")
    await personal_memory.save(user, text)
    return {"message": "Memory saved"}


@app.delete("/entities/{entity_type}/{entity_id}")
async def delete_entity(entity_type: str, entity_id: str, _: Admin) -> dict:
    if entity_type == "user":
        await forget_owner(entity_id)
    elif entity_type in ("agent", "run"):
        found = await personal_memory.call(
            personal_memory.engine.get_all, filters={f"{entity_type}_id": entity_id}, top_k=1000
        )
        for entry in found["results"]:
            await personal_memory.forget(entry["user_id"], memory_id=entry["id"])
    else:
        raise not_found()
    return {"message": "Entity memories deleted"}


@app.post("/reset")
async def reset(_: Admin) -> dict:
    async for user in mongo.users.find({}, {"_id": 1}):
        await personal_memory.forget(str(user["_id"]))
    return {"message": "Saved memories cleared"}


@app.post("/configure")
@app.post("/generate-instructions")
async def managed_configuration(_: Admin) -> None:
    raise ApiError(
        409,
        "MANAGED_CONFIGURATION",
        "Memory providers and extraction rules are managed by the application services.",
    )


@app.get("/health")
async def health() -> dict:
    return {"status": "ok" if personal_memory.engine else "starting"}


@app.get("/metrics", include_in_schema=False)
async def metrics() -> Response:
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)


@app.get("/health/ready")
async def ready() -> dict:
    await mongo.db.command("ping")
    async with httpx.AsyncClient(timeout=5) as client:
        response = await client.get(
            f"{settings.qdrant_url}/readyz", headers={"api-key": settings.qdrant_api_key}
        )
        response.raise_for_status()
    return {"status": "ok"}
