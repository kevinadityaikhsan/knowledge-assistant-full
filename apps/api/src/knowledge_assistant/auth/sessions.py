"""Refresh-token sessions and the refresh cookie."""

from datetime import timedelta

from bson import ObjectId
from fastapi import Response

from knowledge_assistant.auth.tokens import access_token, new_refresh_token
from knowledge_assistant.clients.mongo import auth_sessions
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.time import now

COOKIE_NAME = "refresh_token"
COOKIE_PATH = "/api/v1/auth"


def set_refresh_cookie(response: Response, raw_token: str) -> None:
    response.set_cookie(
        COOKIE_NAME,
        raw_token,
        max_age=settings.refresh_token_days * 86400,
        httponly=True,
        secure=settings.cookie_secure,
        samesite="strict",
        path=COOKIE_PATH,
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(
        COOKIE_NAME,
        path=COOKIE_PATH,
        secure=settings.cookie_secure,
        httponly=True,
        samesite="strict",
    )


def token_response(user: dict) -> dict:
    return {
        "access_token": access_token(user),
        "token_type": "bearer",
        "expires_in": settings.access_token_minutes * 60,
    }


async def start_session(user: dict, response: Response) -> dict:
    raw, digest = new_refresh_token()
    await auth_sessions.insert_one(
        {
            "user_id": user["_id"],
            "password_changed_at": user["password_changed_at"],
            "token_hash": digest,
            "created_at": now(),
            "expires_at": now() + timedelta(days=settings.refresh_token_days),
            "revoked_at": None,
        }
    )
    set_refresh_cookie(response, raw)
    return token_response(user)


async def revoke_sessions(user_id: ObjectId) -> None:
    await auth_sessions.update_many(
        {"user_id": user_id, "revoked_at": None}, {"$set": {"revoked_at": now()}}
    )
