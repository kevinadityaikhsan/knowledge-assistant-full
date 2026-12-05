"""Password invalidation and refresh-session revocation boundaries."""

from datetime import timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from fastapi import FastAPI, Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import ValidationError

from knowledge_assistant.auth import deps, router, sessions, tokens
from knowledge_assistant.main import lifespan
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now
from knowledge_assistant.users import router as users_router


@pytest.mark.parametrize("secret", ["", "short-key"])
async def test_api_startup_rejects_a_weak_signing_secret(
    monkeypatch: pytest.MonkeyPatch,
    secret: str,
) -> None:
    monkeypatch.setattr(tokens.settings, "jwt_secret", secret)
    with pytest.raises(RuntimeError, match="JWT_SECRET"):
        async with lifespan(FastAPI()):
            pass


async def test_access_token_requires_the_current_password(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {
        "_id": ObjectId(),
        "role": "user",
        "group_id": "default",
        "password_changed_at": now(),
        "is_active": True,
        "must_change_password": False,
        "suggestion_language": "auto",
    }
    credentials = HTTPAuthorizationCredentials(
        scheme="Bearer", credentials=tokens.access_token(user)
    )
    monkeypatch.setattr(deps, "users", SimpleNamespace(find_one=AsyncMock(return_value=user)))
    monkeypatch.setattr(deps.rate_limit, "hit", AsyncMock())
    request = SimpleNamespace(state=SimpleNamespace(), url=SimpleNamespace(path="/api/v1/me"))
    assert await deps.current_user(request, credentials) == user
    user["password_changed_at"] += timedelta(seconds=1)
    with pytest.raises(ApiError) as failure:
        await deps.current_user(request, credentials)
    assert failure.value.code == "TOKEN_EXPIRED"


@pytest.mark.parametrize("revoked", [False, True])
async def test_refresh_losing_a_rotation_requires_a_live_session(
    monkeypatch: pytest.MonkeyPatch,
    revoked: bool,
) -> None:
    session = {
        "_id": ObjectId(),
        "user_id": ObjectId(),
        "token_hash": "old",
        "password_changed_at": now(),
    }
    find = AsyncMock(side_effect=[session, None if revoked else session])
    update = AsyncMock(return_value=SimpleNamespace(modified_count=0))
    monkeypatch.setattr(router, "auth_sessions", SimpleNamespace(find_one=find, update_one=update))
    monkeypatch.setattr(
        router, "users", SimpleNamespace(find_one=AsyncMock(return_value={"id": 1}))
    )
    monkeypatch.setattr(router, "token_response", lambda _: {"access_token": "access"})
    response = Response()
    request = SimpleNamespace(cookies={router.COOKIE_NAME: "refresh"})
    if revoked:
        with pytest.raises(ApiError) as failure:
            await router.refresh(request, response)
        assert failure.value.code == "SESSION_EXPIRED"
    else:
        assert await router.refresh(request, response) == {"access_token": "access"}
    assert "set-cookie" not in response.headers
    assert update.await_args.args[0]["revoked_at"] is None
    assert (
        router.users.find_one.await_args.args[0]["password_changed_at"]
        == session["password_changed_at"]
    )


async def test_session_created_after_password_reset_cannot_refresh_old_credentials(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    authenticated = {"_id": ObjectId(), "password_changed_at": now()}
    current = {**authenticated, "password_changed_at": now() + timedelta(seconds=1)}
    stored = {}

    async def insert(record: dict) -> None:
        stored.update(record, _id=ObjectId())

    async def account(query: dict) -> dict | None:
        return current if all(current.get(key) == value for key, value in query.items()) else None

    current["is_active"] = True
    collection = SimpleNamespace(
        insert_one=insert,
        find_one=AsyncMock(side_effect=lambda _: stored),
        update_one=AsyncMock(return_value=SimpleNamespace(modified_count=1)),
    )
    monkeypatch.setattr(sessions, "auth_sessions", collection)
    monkeypatch.setattr(router, "auth_sessions", collection)
    monkeypatch.setattr(router, "users", SimpleNamespace(find_one=account))
    monkeypatch.setattr(sessions, "token_response", lambda _: {})
    monkeypatch.setattr(router, "token_response", lambda _: {"access_token": "renewed"})
    await sessions.start_session(authenticated, Response())
    request = SimpleNamespace(cookies={router.COOKIE_NAME: "refresh"})
    with pytest.raises(ApiError) as failure:
        await router.refresh(request, Response())
    assert failure.value.code == "SESSION_EXPIRED"
    collection.update_one.assert_not_awaited()


class Sessions:
    """One refresh session whose token rotates."""

    def __init__(self, token_hash: str) -> None:
        self.session = {
            "_id": ObjectId(),
            "user_id": ObjectId(),
            "token_hash": token_hash,
            "password_changed_at": now(),
            "revoked_at": None,
            "expires_at": now() + timedelta(days=1),
        }

    def matches(self, query: dict) -> bool:
        options = query.get("$or", [query])
        return any(
            all(
                self.session.get(key) == value
                for key, value in option.items()
                if not isinstance(value, dict)
            )
            for option in options
        )

    async def find_one(self, query: dict) -> dict | None:
        return dict(self.session) if self.matches(query) else None

    async def update_one(self, query: dict, update: dict) -> SimpleNamespace:
        if not self.matches(query):
            return SimpleNamespace(modified_count=0)
        self.session.update(update["$set"])
        return SimpleNamespace(modified_count=1)


async def test_a_logout_that_lost_the_race_with_a_refresh_still_ends_the_session(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = Sessions(tokens.hash_refresh_token("first"))
    monkeypatch.setattr(router, "auth_sessions", stored)
    monkeypatch.setattr(
        router, "users", SimpleNamespace(find_one=AsyncMock(return_value={"_id": 1}))
    )
    monkeypatch.setattr(router, "token_response", lambda _: {"access_token": "access"})
    request = SimpleNamespace(cookies={router.COOKIE_NAME: "first"})
    await router.refresh(request, Response())
    assert stored.session["token_hash"] != tokens.hash_refresh_token("first")
    await router.logout(request)
    assert stored.session["revoked_at"] is not None


def test_password_and_email_fields_are_bounded_before_any_hashing() -> None:
    with pytest.raises(ValidationError):
        users_router.PasswordChange(current_password="x" * 1025, new_password="long enough")
    with pytest.raises(ValidationError):
        users_router.UserCreate(email="a" * 310 + "@example.com", name="Long")
    assert users_router.PasswordChange(current_password="x" * 1024, new_password="long enough")
