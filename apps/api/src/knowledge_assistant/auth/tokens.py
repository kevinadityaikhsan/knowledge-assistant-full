"""Access tokens, file-link tokens (both JWT) and opaque refresh tokens."""

import hashlib
import secrets
from datetime import timedelta

import jwt

from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now

ALGORITHM = "HS256"


def _encode(claims: dict, minutes: int) -> str:
    issued = now()
    payload = {**claims, "iat": issued, "exp": issued + timedelta(minutes=minutes)}
    return jwt.encode(payload, settings.jwt_secret, algorithm=ALGORITHM)


def _decode(token: str, purpose: str) -> dict:
    claims = jwt.decode(token, settings.jwt_secret, algorithms=[ALGORITHM])
    if claims.get("purpose") != purpose:
        raise jwt.InvalidTokenError("wrong purpose")
    return claims


def password_stamp(user: dict) -> int:
    """Password-change timestamp in milliseconds, used to invalidate issued tokens."""
    return int(user["password_changed_at"].timestamp() * 1000)


def access_token(user: dict) -> str:
    claims = {
        "sub": str(user["_id"]),
        "role": user["role"],
        "dept": user["department"],
        "pwd": password_stamp(user),
        "purpose": "access",
    }
    return _encode(claims, settings.access_token_minutes)


def read_access_token(token: str) -> dict:
    try:
        return _decode(token, "access")
    except jwt.ExpiredSignatureError as exc:
        raise ApiError(401, "TOKEN_EXPIRED", "Access token expired.") from exc
    except jwt.InvalidTokenError as exc:
        raise ApiError(401, "UNAUTHORIZED", "Log in first.") from exc


def file_token(document_id: str) -> str:
    return _encode({"sub": document_id, "purpose": "file"}, settings.file_link_minutes)


def read_file_token(token: str) -> str:
    try:
        return _decode(token, "file")["sub"]
    except jwt.InvalidTokenError as exc:
        raise ApiError(
            401, "LINK_EXPIRED", "This link has expired. Open the citation again."
        ) from exc


def new_refresh_token() -> tuple[str, str]:
    """Returns the raw token for the cookie and its hash for the database."""
    raw = secrets.token_urlsafe(32)
    return raw, hash_refresh_token(raw)


def hash_refresh_token(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()
