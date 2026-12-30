"""FastAPI application: routers, middleware, error handling and startup."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from prometheus_fastapi_instrumentator import Instrumentator

from knowledge_assistant import health, tracing
from knowledge_assistant.auth.router import router as auth_router
from knowledge_assistant.chat.router import router as chat_router
from knowledge_assistant.chat.stream import drain_background
from knowledge_assistant.chatrooms.router import router as chatrooms_router
from knowledge_assistant.chatrooms.sections import router as sections_router
from knowledge_assistant.clients import mongo, neo4j, storage
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.documents.router import router as documents_router
from knowledge_assistant.insights.router import router as insights_router
from knowledge_assistant.personal_memory.router import router as memory_router
from knowledge_assistant.personal_memory.service import personal_memory
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import install_error_handlers
from knowledge_assistant.shared.logging import RequestIdMiddleware, setup_logging
from knowledge_assistant.spaces.facts import router as facts_router
from knowledge_assistant.spaces.kinds import router as kinds_router
from knowledge_assistant.spaces.router import router as spaces_router
from knowledge_assistant.users.groups import router as groups_router
from knowledge_assistant.users.router import router as users_router
from knowledge_assistant.users.service import seed_first_admin
from knowledge_assistant.visualizations.router import router as visualizations_router


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    if len(settings.jwt_secret.encode()) < 32:
        raise RuntimeError("JWT_SECRET must contain at least 32 bytes")
    await mongo.ensure_indexes()
    await neo4j.ensure_schema()
    await storage.ensure_bucket()
    await seed_first_admin()
    tracing.setup()
    await personal_memory.start()
    yield
    # Follow-up work after answers, such as coverage checks, saves before the clients close.
    await drain_background(10)
    await personal_memory.stop()
    await mongo.client.close()
    await neo4j.driver.close()
    await redis.aclose()


def create_app() -> FastAPI:
    setup_logging()
    docs = settings.is_development
    app = FastAPI(
        title="Knowledge Assistant API",
        version="0.1.0",
        lifespan=lifespan,
        docs_url="/docs" if docs else None,
        redoc_url=None,
        openapi_url="/openapi.json" if docs else None,
    )
    install_error_handlers(app)
    # A streaming answer or file counts until its first byte, in buckets up to ten seconds.
    Instrumentator(
        excluded_handlers=["/metrics", "/api/v1/health.*"], should_exclude_streaming_duration=True
    ).instrument(app, latency_lowr_buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10)).expose(
        app, include_in_schema=False
    )
    app.add_middleware(RequestIdMiddleware)

    api = APIRouter(prefix="/api/v1")
    for router in (
        health.router,
        auth_router,
        users_router,
        groups_router,
        spaces_router,
        facts_router,
        kinds_router,
        chatrooms_router,
        chat_router,
        sections_router,
        documents_router,
        insights_router,
        memory_router,
        visualizations_router,
    ):
        api.include_router(router)
    app.include_router(api)
    return app


app = create_app()
