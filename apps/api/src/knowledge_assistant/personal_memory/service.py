"""Owner-scoped access to the Mem0 service."""

import asyncio
import logging
from typing import Any
from uuid import UUID

import httpx
from bson import ObjectId

from knowledge_assistant.clients.mongo import messages
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, not_found

logger = logging.getLogger(__name__)


def enabled(user: dict) -> bool:
    return user.get("memory_enabled", True)


def item(record: dict) -> dict:
    return {
        "id": record["id"],
        "text": record["memory"],
        "created_at": record.get("created_at"),
        "updated_at": record.get("updated_at"),
    }


class PersonalMemory:
    def __init__(self) -> None:
        self.client: httpx.AsyncClient | None = None

    async def start(self) -> None:
        self.client = httpx.AsyncClient(
            base_url=settings.mem0_url,
            headers={"X-API-Key": settings.mem0_api_key},
            timeout=40,
        )

    async def stop(self) -> None:
        if self.client:
            await self.client.aclose()
            self.client = None

    async def request(self, method: str, user_id: str, path: str = "", **kwargs: Any) -> Any:
        try:
            if self.client is None:
                raise RuntimeError("Mem0 client is not started")
            response = await self.client.request(
                method, f"/internal/users/{user_id}{path}", **kwargs
            )
            if response.status_code in (404, 409, 422):
                error = response.json()["error"]
                raise ApiError(
                    response.status_code, error["code"], error["message"], error.get("details")
                )
            response.raise_for_status()
            return response.json() if response.content else None
        except ApiError:
            raise
        except (httpx.HTTPError, RuntimeError, ValueError, KeyError, TypeError) as error:
            raise ApiError(
                503, "MEMORY_UNAVAILABLE", "Saved memory is temporarily unavailable."
            ) from error

    async def listing(self, user_id: str) -> list[dict]:
        return await self.request("GET", user_id, "/memories")

    async def recall(self, user: dict, question: str) -> list[dict]:
        if not enabled(user) or self.client is None:
            return []
        try:
            async with asyncio.timeout(2):
                return await self.request(
                    "POST", str(user["_id"]), "/recall", json={"question": question}
                )
        except Exception:
            logger.warning("Saved-memory recall unavailable", exc_info=True)
            return []

    async def save(self, user: dict, text: str, room_id: str | None = None) -> None:
        await self.request(
            "POST", str(user["_id"]), "/memories", json={"text": text, "room_id": room_id}
        )

    async def edit(self, user_id: str, memory_id: str, text: str) -> None:
        try:
            memory_id = str(UUID(memory_id))
        except ValueError:
            raise not_found() from None
        await self.request("PATCH", user_id, f"/memories/{memory_id}", json={"text": text})

    async def forget(
        self, user_id: str, memory_id: str | None = None, room_id: str | None = None
    ) -> None:
        params = {
            key: value
            for key, value in {"memory_id": memory_id, "room_id": room_id}.items()
            if value is not None
        }
        await self.request("DELETE", user_id, "/memories", params=params)

    async def set_enabled(self, user_id: str, value: bool) -> None:
        await self.request("PATCH", user_id, "/settings", json={"enabled": value})

    async def schedule(
        self, assistant_id: str, user: dict, question: str, room_id: ObjectId
    ) -> None:
        if enabled(user):
            await messages.update_one(
                {
                    "_id": ObjectId(assistant_id),
                    "user_id": user["_id"],
                    "chatroom_id": room_id,
                    "role": "assistant",
                },
                {
                    "$set": {
                        "memory_job": {
                            "status": "pending",
                            "attempts": 0,
                            "revision": user.get("memory_revision", 0),
                            "question": question,
                            "room_id": room_id,
                        }
                    }
                },
            )


personal_memory = PersonalMemory()
