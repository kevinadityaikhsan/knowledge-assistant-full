"""Memory-service transport, ownership and durable scheduling boundaries."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from knowledge_assistant.personal_memory import internal, service
from knowledge_assistant.shared.errors import ApiError, install_error_handlers


async def test_client_scopes_requests_and_keeps_service_auth_errors_out_of_user_sessions() -> None:
    seen = []

    def respond(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.method == "GET":
            return httpx.Response(200, json=[])
        return httpx.Response(401, json={"detail": "Service key invalid"})

    memory = service.PersonalMemory()
    async with httpx.AsyncClient(
        base_url="http://mem0",
        transport=httpx.MockTransport(respond),
        headers={"X-API-Key": "service-key"},
    ) as client:
        memory.client = client
        user = {"_id": ObjectId()}
        assert await memory.listing(str(user["_id"])) == []
        with pytest.raises(ApiError) as failure:
            await memory.save(user, "Concise answers")
        assert failure.value.status == 503
    assert seen[0].url.path == f"/internal/users/{user['_id']}/memories"
    assert seen[0].headers["X-API-Key"] == "service-key"
    assert json.loads(seen[1].content)["text"] == "Concise answers"


async def test_unavailable_recall_falls_back_and_invalid_ids_never_form_remote_paths() -> None:
    memory = service.PersonalMemory()

    def unavailable(_: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Mem0 unavailable")

    async with httpx.AsyncClient(
        base_url="http://mem0", transport=httpx.MockTransport(unavailable)
    ) as client:
        memory.client = client
        assert await memory.recall({"_id": ObjectId()}, "Question") == []
        with pytest.raises(ApiError) as failure:
            await memory.edit(str(ObjectId()), "../../settings", "Text")
        assert failure.value.status == 404


async def test_background_jobs_remain_durable_when_mem0_is_down(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = AsyncMock()
    monkeypatch.setattr(service, "messages", SimpleNamespace(update_one=update))
    memory = service.PersonalMemory()
    user = {"_id": ObjectId(), "memory_revision": 7}
    room, message = ObjectId(), ObjectId()
    await memory.schedule(str(message), user, "Concise answers", room)
    query, change = update.await_args.args
    assert query == {
        "_id": message,
        "user_id": user["_id"],
        "chatroom_id": room,
        "role": "assistant",
    }
    assert change["$set"]["memory_job"]["revision"] == 7
    assert change["$set"]["memory_job"]["status"] == "pending"


async def test_internal_routes_require_service_key_and_reload_owner(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId(), "is_active": True}
    find = AsyncMock(return_value=user)
    listing = AsyncMock(return_value=[])
    monkeypatch.setattr(internal.settings, "mem0_api_key", "internal-secret")
    monkeypatch.setattr(internal, "users", SimpleNamespace(find_one=find))
    monkeypatch.setattr(internal.personal_memory, "listing", listing)
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(internal.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://mem0"
    ) as client:
        path = f"/internal/users/{user['_id']}/memories"
        assert (
            await client.get(path, headers={"Authorization": "Bearer browser-token"})
        ).status_code == 401
        find.assert_not_awaited()
        response = await client.get(path, headers={"X-API-Key": "internal-secret"})
        assert response.status_code == 200
        listing.assert_awaited_once_with(str(user["_id"]))
        find.assert_awaited_once_with({"_id": user["_id"], "is_active": True})
        find.return_value = None
        response = await client.get(path, headers={"X-API-Key": "internal-secret"})
        assert response.status_code == 404
