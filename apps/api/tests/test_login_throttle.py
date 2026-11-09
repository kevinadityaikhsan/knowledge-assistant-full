from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from fastapi import FastAPI

from knowledge_assistant.auth import router
from knowledge_assistant.shared.errors import ApiError, install_error_handlers


async def test_forwarded_addresses_and_email_case_cannot_reset_login_attempts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    attempts = {}

    async def hit(scope: str, key: str, limit: int, seconds: int) -> None:
        attempts[key] = attempts.get(key, 0) + 1
        if attempts[key] > limit:
            raise ApiError(429, "RATE_LIMITED", "Try again later.")

    monkeypatch.setattr(router.rate_limit, "hit", hit)
    monkeypatch.setattr(router, "users", SimpleNamespace(find_one=AsyncMock(return_value=None)))
    monkeypatch.setattr(router, "verify_password", AsyncMock(return_value=False))
    app = FastAPI()
    install_error_handlers(app)
    app.include_router(router.router)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as client:
        for i in range(7):
            response = await client.post(
                "/auth/login",
                headers={"X-Forwarded-For": f"203.0.113.{i}"},
                json={
                    "email": " Person@Example.com " if i % 2 else "person@example.com",
                    "password": "wrong",
                },
            )
            assert response.status_code == (401 if i < 5 else 429)
    assert set(attempts) == {"person@example.com"}
