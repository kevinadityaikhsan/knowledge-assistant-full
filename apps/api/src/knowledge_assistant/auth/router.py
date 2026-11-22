"""Login, token refresh and logout."""

from datetime import timedelta

from fastapi import APIRouter, Request, Response
from pydantic import BaseModel, Field

from knowledge_assistant.auth.passwords import verify_password
from knowledge_assistant.auth.sessions import (
    COOKIE_NAME,
    clear_refresh_cookie,
    set_refresh_cookie,
    start_session,
    token_response,
)
from knowledge_assistant.auth.tokens import hash_refresh_token, new_refresh_token
from knowledge_assistant.clients.mongo import auth_sessions, users
from knowledge_assistant.metrics import LOGIN_FAILURES
from knowledge_assistant.settings import settings
from knowledge_assistant.shared import rate_limit
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now
from knowledge_assistant.users.views import user_out

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    email: str = Field(max_length=320)
    password: str = Field(max_length=1024)


@router.post("/login")
async def login(body: LoginBody, request: Request, response: Response) -> dict:
    email = body.email.strip().lower()
    # Attempts count per client and per account. NGINX overwrites X-Forwarded-For with the
    # client's address; the API trusts it because only NGINX reaches the API port.
    client = request.headers.get("x-forwarded-for") or getattr(request.client, "host", "unknown")
    await rate_limit.hit("login", f"client:{client}", 20, 60)
    await rate_limit.hit("login", f"account:{email}", 5, 60)
    user = await users.find_one({"email": email})
    if not await verify_password(body.password, user["password_hash"] if user else None):
        LOGIN_FAILURES.inc()
        raise ApiError(401, "INVALID_CREDENTIALS", "Wrong email or password.")
    if not user["is_active"]:
        raise ApiError(403, "ACCOUNT_DISABLED", "This account is disabled. Contact an admin.")
    return {**await start_session(user, response), "user": user_out(user)}


@router.post("/refresh")
async def refresh(request: Request, response: Response) -> dict:
    raw = request.cookies.get(COOKIE_NAME)
    session = raw and await auth_sessions.find_one(
        {"token_hash": hash_refresh_token(raw), "revoked_at": None, "expires_at": {"$gt": now()}}
    )
    user = session and await users.find_one(
        {
            "_id": session["user_id"],
            "is_active": True,
            "password_changed_at": session.get("password_changed_at"),
        }
    )
    if not user:
        raise ApiError(401, "SESSION_EXPIRED", "Please log in again.")
    new_raw, digest = new_refresh_token()
    rotated = await auth_sessions.update_one(
        {
            "_id": session["_id"],
            "token_hash": session["token_hash"],
            "revoked_at": None,
            "expires_at": {"$gt": now()},
        },
        {
            "$set": {
                "token_hash": digest,
                # A logout that sent the previous cookie still ends the rotated session.
                "previous_hash": session["token_hash"],
                "expires_at": now() + timedelta(days=settings.refresh_token_days),
            }
        },
    )
    # Concurrent refreshes keep the winning cookie while revoked sessions cannot renew.
    if rotated.modified_count:
        set_refresh_cookie(response, new_raw)
    elif not await auth_sessions.find_one(
        {"_id": session["_id"], "revoked_at": None, "expires_at": {"$gt": now()}}
    ):
        raise ApiError(401, "SESSION_EXPIRED", "Please log in again.")
    return token_response(user)


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    raw = request.cookies.get(COOKIE_NAME)
    if raw:
        digest = hash_refresh_token(raw)
        await auth_sessions.update_one(
            {"$or": [{"token_hash": digest}, {"previous_hash": digest}]},
            {"$set": {"revoked_at": now()}},
        )
    response = Response(status_code=204)
    clear_refresh_cookie(response)
    return response
