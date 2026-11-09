"""Argon2id password hashing and temporary password generation."""

import secrets
import string

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()
_dummy_hash = _hasher.hash("timing-equalizer")
_alphabet = string.ascii_letters + string.digits


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, password_hash: str | None) -> bool:
    # Unknown accounts undergo the same Argon2id verification operation.
    matches = _hasher.verify(password, password_hash or _dummy_hash)
    return matches and password_hash is not None


def temporary_password(length: int = 16) -> str:
    return "".join(secrets.choice(_alphabet) for _ in range(length))
