"""Admin feedback filtering, privacy and query validation."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from fastapi import FastAPI

from knowledge_assistant.auth.deps import current_user
from knowledge_assistant.insights import router
from knowledge_assistant.shared.errors import install_error_handlers
from knowledge_assistant.shared.time import now


@pytest.mark.parametrize("rating", ["up", "down"])
async def test_admin_feedback_uses_rating_date_without_account_identity(
    monkeypatch: pytest.MonkeyPatch, rating: str
) -> None:
    at = now()
    message = {
        "_id": ObjectId(),
        "user_id": ObjectId(),
        "chatroom_id": ObjectId(),
        "role": "assistant",
        "question": "What is the policy?",
        "content": "The policy.",
        "created_at": at - timedelta(days=60),
        "space_ids": ["finance"],
        "citations": [],
        "feedback": {"rating": rating, "at": at, "reason": None, "comment": None},
    }
    cursor = MagicMock()
    cursor.sort.return_value = cursor
    cursor.limit.return_value = cursor
    cursor.to_list = AsyncMock(return_value=[message])
    find = MagicMock(return_value=cursor)
    monkeypatch.setattr(router, "messages", SimpleNamespace(find=find))
    monkeypatch.setattr(router, "document_statuses", AsyncMock(return_value={}))
    app = FastAPI()
    app.include_router(router.router, prefix="/api/v1")
    install_error_handlers(app)
    user = {"role": "admin"}
    app.dependency_overrides[current_user] = lambda: user
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        response = await client.get(
            "/api/v1/insights/feedback", params={"rating": rating, "space_id": "finance"}
        )
        assert response.status_code == 200
        assert response.json()[0]["question"] == message["question"]
        assert not {"user_id", "chatroom_id", "email", "name"} & response.json()[0].keys()
        query = find.call_args.args[0]
        assert query["role"] == "assistant"
        assert query["feedback.rating"] == rating and query["space_ids"] == "finance"
        assert "created_at" not in query
        assert at - timedelta(days=31) < query["feedback.at"]["$gte"] <= at
        assert (await client.get("/api/v1/insights/feedback?rating=unknown")).status_code == 422
        assert (await client.get("/api/v1/insights/feedback?days=0")).status_code == 422
        user["role"] = "user"
        assert (await client.get("/api/v1/insights/feedback?rating=" + rating)).status_code == 403
