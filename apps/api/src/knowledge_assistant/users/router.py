"""The signed-in user's account, and account management for admins."""

import re
from typing import Annotated, Literal, Self

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import APIRouter, Depends, Query, Request, Response
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from knowledge_assistant.auth import rate_limit
from knowledge_assistant.auth.deps import AdminUser, CurrentUser
from knowledge_assistant.auth.passwords import hash_password, temporary_password, verify_password
from knowledge_assistant.auth.sessions import revoke_sessions, start_session
from knowledge_assistant.auth.tokens import password_stamp
from knowledge_assistant.auth.views import user_out
from knowledge_assistant.chatrooms.service import chat_language
from knowledge_assistant.clients.mongo import chatrooms, groups, users
from knowledge_assistant.clients.redis import redis
from knowledge_assistant.documents.service import pending_uploads
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.catalog import CatalogId, require_entry
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.pagination import Page
from knowledge_assistant.shared.time import iso, jakarta_day_start, jakarta_next_midnight, now
from knowledge_assistant.usage.totals import daily_limit, usage_by_user, usage_today
from knowledge_assistant.users.service import create_user
from knowledge_assistant.users.views import account_out, user_admin_out

router = APIRouter(tags=["users"])

EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
Role = Literal["user", "admin"]
# An account's own daily cost limit in USD as a JSON number, where null is the shared default.
DailyLimit = Annotated[
    float,
    Field(strict=True, ge=0, le=1000, allow_inf_nan=False),
    AfterValidator(lambda value: value + 0.0),
]
NO_ADMIN_LIMIT = "Admins have no daily cost limit."
DisplayName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class PasswordChange(BaseModel):
    current_password: str | None = Field(None, max_length=1024)
    new_password: str = Field(min_length=8, max_length=128)


class UserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    email: str = Field(max_length=320)
    name: DisplayName
    group_id: CatalogId = "default"
    role: Role = "user"
    daily_cost_limit_usd: DailyLimit | None = None

    @field_validator("email")
    @classmethod
    def valid_email(cls, value: str) -> str:
        if not EMAIL.match(value.strip()):
            raise ValueError("Must be a valid email address.")
        return value.strip().lower()

    @model_validator(mode="after")
    def no_admin_limit(self) -> Self:
        if self.role == "admin" and self.daily_cost_limit_usd is not None:
            raise ValueError(NO_ADMIN_LIMIT)
        return self


class UserUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: DisplayName | None = None
    group_id: CatalogId | None = None
    role: Role | None = None
    is_active: bool | None = None
    daily_cost_limit_usd: DailyLimit | None = None


async def _find_user(user_id: str) -> dict:
    try:
        user = await users.find_one({"_id": ObjectId(user_id)})
    except InvalidId:
        user = None
    if user is None:
        raise not_found()
    return user


@router.get("/me")
async def me(user: CurrentUser) -> dict:
    total = (await usage_by_user([user["_id"]]))[user["_id"]]
    today = await usage_today(user["_id"])
    is_admin = user["role"] == "admin"
    return {
        "user": user_out(user),
        "quota": {
            "active_chatrooms": await chatrooms.count_documents(
                {"user_id": user["_id"], "deleted_at": None}
            ),
            "pending_uploads": await pending_uploads(user["_id"]),
            "max_pending_uploads": None if is_admin else settings.max_pending_uploads,
        },
        "usage_today": {
            "cost_usd": today["cost_usd"],
            "limit_usd": daily_limit(user),
            "resets_at": iso(jakarta_next_midnight()),
        },
        "usage_total": total,
        "chat_language": await chat_language(user),
    }


class Preferences(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Automatic follows the language of the user's latest answer.
    suggestion_language: Literal["auto", "en", "id"]


@router.patch("/me")
async def update_me(body: Preferences, user: CurrentUser) -> dict:
    """Saves the signed-in user's preferences and returns their account as `GET /me` does."""
    changes = {"suggestion_language": body.suggestion_language, "updated_at": now()}
    await users.update_one({"_id": user["_id"]}, {"$set": changes})
    return await me({**user, **changes})


def _signed_in_with_temporary_password(user: dict, request: Request) -> bool:
    """The token was issued under the current, temporary password, so it signed in with it."""
    return user["must_change_password"] and request.state.password_stamp == password_stamp(user)


@router.post("/me/password", status_code=204)
async def change_password(
    body: PasswordChange, user: CurrentUser, request: Request, response: Response
) -> None:
    """A session that signed in with a temporary password sets the new one without repeating it."""
    await rate_limit.hit("login", f"password:{user['_id']}", 5, 60)
    if not _signed_in_with_temporary_password(user, request) and not await verify_password(
        body.current_password or "", user["password_hash"]
    ):
        raise ApiError(401, "INVALID_CREDENTIALS", "The current password is wrong.")
    changed = {
        "password_hash": await hash_password(body.new_password),
        "password_changed_at": now(),
        "must_change_password": False,
        "updated_at": now(),
    }
    # The write applies only to the checked password, so a reset that lands meanwhile wins.
    written = await users.update_one(
        {"_id": user["_id"], "password_changed_at": user["password_changed_at"]}, {"$set": changed}
    )
    if not written.matched_count:
        raise ApiError(401, "SESSION_EXPIRED", "Your password was just reset. Log in again.")
    # Every session ends with the old password, and this browser gets a new one.
    await revoke_sessions(user["_id"])
    await start_session({**user, **changed}, response)


@router.get("/users")
async def list_users(
    _: AdminUser,
    page: Annotated[Page, Depends()],
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> dict:
    query: dict = {}
    if q:
        pattern = {"$regex": re.escape(q.strip()), "$options": "i"}
        query = {"$or": [{"name": pattern}, {"email": pattern}]}
    total = await users.count_documents(query)
    order = [("created_at", -1), ("_id", -1)]
    cursor = users.find(query).sort(order).skip(page.skip).limit(page.page_size)
    found = await cursor.to_list()
    ids = [u["_id"] for u in found]
    today = await usage_by_user(ids, jakarta_day_start())
    all_time = await usage_by_user(ids)
    items = [user_admin_out(u, today[u["_id"]], all_time[u["_id"]]) for u in found]
    return page.result(items, total)


@router.post("/users", status_code=201)
async def add_user(body: UserCreate, admin: AdminUser) -> dict:
    await require_entry(groups, body.group_id)
    password = temporary_password()
    user = await create_user(
        email=body.email,
        name=body.name,
        group_id=body.group_id,
        role=body.role,
        password=password,
        must_change_password=True,
        created_by=admin["_id"],
        daily_cost_limit_usd=body.daily_cost_limit_usd,
    )
    return {"user": account_out(user), "temporary_password": password}


@router.patch("/users/{user_id}")
async def update_user(user_id: str, body: UserUpdate, admin: AdminUser) -> dict:
    user = await _find_user(user_id)
    changes = body.model_dump(exclude_none=True)
    # A null limit is a change too: the account returns to the shared default.
    if "daily_cost_limit_usd" in body.model_fields_set:
        changes["daily_cost_limit_usd"] = body.daily_cost_limit_usd
    # An admin account holds no limit: promotion clears it, and none can be set while admin.
    if changes.get("role", user["role"]) == "admin":
        if changes.get("daily_cost_limit_usd") is not None:
            raise ApiError(409, "INVALID_STATE", NO_ADMIN_LIMIT)
        if changes.get("role") == "admin":
            changes["daily_cost_limit_usd"] = None
    if body.group_id is not None:
        await require_entry(groups, body.group_id)
    if changes.get("is_active") is False or changes.get("role") == "user":
        user = await _disable_or_demote(user, admin, changes)
    elif changes:
        await users.update_one({"_id": user["_id"]}, {"$set": {**changes, "updated_at": now()}})
    if changes.get("is_active") is False:
        await revoke_sessions(user["_id"])
    return account_out({**user, **changes})


async def _disable_or_demote(user: dict, admin: dict, changes: dict) -> dict:
    """Disables or demotes an account under the admin lock, always keeping one active admin."""
    async with redis.lock("users:admin-roles", timeout=10, blocking_timeout=10):
        user = await _find_user(str(user["_id"]))
        if user["role"] == "admin":
            if user["_id"] == admin["_id"]:
                raise ApiError(
                    409, "INVALID_STATE", "You can't disable or demote your own account."
                )
            acting = {"_id": admin["_id"], "role": "admin", "is_active": True}
            others = {"_id": {"$ne": user["_id"]}, "role": "admin", "is_active": True}
            if not await users.find_one(acting, {"_id": 1}):
                raise ApiError(403, "FORBIDDEN", "Only an active admin can change admin accounts.")
            if not await users.find_one(others, {"_id": 1}):
                raise ApiError(409, "LAST_ADMIN", "Keep at least one active admin account.")
        await users.update_one({"_id": user["_id"]}, {"$set": {**changes, "updated_at": now()}})
    return user


@router.post("/users/{user_id}/reset-password")
async def reset_password(user_id: str, _: AdminUser) -> dict:
    user = await _find_user(user_id)
    password = temporary_password()
    await users.update_one(
        {"_id": user["_id"]},
        {
            "$set": {
                "password_hash": await hash_password(password),
                "password_changed_at": now(),
                "must_change_password": True,
                "updated_at": now(),
            }
        },
    )
    await revoke_sessions(user["_id"])
    return {"temporary_password": password}
