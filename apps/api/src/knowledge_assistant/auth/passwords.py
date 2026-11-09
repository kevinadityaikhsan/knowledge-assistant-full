"""Argon2id password hashing and temporary password generation."""

import asyncio
import secrets
import string
from concurrent.futures import ThreadPoolExecutor
from functools import partial

from pwdlib import PasswordHash

_hasher = PasswordHash.recommended()
_dummy_hash = _hasher.hash("timing-equalizer")
_alphabet = string.ascii_letters + string.digits
_password_worker = ThreadPoolExecutor(max_workers=1, thread_name_prefix="password")


async def hash_password(password: str) -> str:
    return await asyncio.get_running_loop().run_in_executor(
        _password_worker, _hasher.hash, password
    )


async def verify_password(password: str, password_hash: str | None) -> bool:
    # Unknown accounts undergo the same Argon2id verification operation.
    matches = await asyncio.get_running_loop().run_in_executor(
        _password_worker, partial(_hasher.verify, password, password_hash or _dummy_hash)
    )
    return matches and password_hash is not None


def temporary_password(length: int = 16) -> str:
    return "".join(secrets.choice(_alphabet) for _ in range(length))
