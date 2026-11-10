"""FastAPI dependencies for the signed-in user and for admin-only routes."""

from typing import Annotated

from bson import ObjectId
from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from knowledge_assistant.auth.tokens import password_stamp, read_access_token
from knowledge_assistant.clients.mongo import users
from knowledge_assistant.shared import rate_limit
from knowledge_assistant.shared.errors import ApiError

_bearer = HTTPBearer(auto_error=False)

PASSWORD_CHANGE_PATHS = {"/api/v1/me", "/api/v1/me/password"}


async def current_user(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> dict:
    if credentials is None:
        raise ApiError(401, "UNAUTHORIZED", "Log in first.")
    claims = read_access_token(credentials.credentials)
    if not ObjectId.is_valid(claims.get("sub")):
        raise ApiError(401, "UNAUTHORIZED", "Log in first.")
    request.state.password_stamp = claims.get("pwd")
    user = await users.find_one({"_id": ObjectId(claims["sub"]), "is_active": True})
    if user is None:
        raise ApiError(401, "UNAUTHORIZED", "Log in first.")
    if claims.get("pwd") != password_stamp(user):
        raise ApiError(401, "TOKEN_EXPIRED", "Refresh your session to continue.")
    if user["must_change_password"] and request.url.path not in PASSWORD_CHANGE_PATHS:
        raise ApiError(403, "PASSWORD_CHANGE_REQUIRED", "Change your temporary password first.")
    await rate_limit.hit("other", str(user["_id"]), 120, 60)
    return user


CurrentUser = Annotated[dict, Depends(current_user)]


async def require_admin(user: CurrentUser) -> dict:
    if user["role"] != "admin":
        raise ApiError(403, "FORBIDDEN", "Admins only.")
    return user


AdminUser = Annotated[dict, Depends(require_admin)]
