"""Creating accounts, including the first admin."""

import logging

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

from knowledge_assistant.auth.passwords import hash_password
from knowledge_assistant.clients.mongo import users
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now

logger = logging.getLogger(__name__)


async def create_user(
    *,
    email: str,
    name: str,
    department: str,
    role: str,
    password: str,
    must_change_password: bool,
    created_by: ObjectId | None,
) -> dict:
    created = now()
    user = {
        "email": email.strip().lower(),
        "password_hash": await hash_password(password),
        "password_changed_at": created,
        "must_change_password": must_change_password,
        "name": name.strip(),
        "department": department,
        "role": role,
        "is_active": True,
        "chat_sections": [],
        "created_by": created_by,
        "created_at": created,
        "updated_at": created,
    }
    try:
        result = await users.insert_one(user)
    except DuplicateKeyError as exc:
        raise ApiError(409, "EMAIL_TAKEN", "This email is already registered.") from exc
    return {**user, "_id": result.inserted_id}


async def seed_first_admin() -> None:
    email = settings.first_admin_email.strip().lower()
    if not email or await users.find_one({"email": email}):
        return
    await create_user(
        email=email,
        name=settings.first_admin_name,
        department=settings.first_admin_department,
        role="admin",
        password=settings.first_admin_password,
        must_change_password=False,
        created_by=None,
    )
    logger.info("Created the first admin %s", email)
