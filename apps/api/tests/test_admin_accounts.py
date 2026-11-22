"""Admin accounts: the last active admin and the first admin."""

import asyncio
from contextlib import asynccontextmanager
from types import SimpleNamespace

import pytest
from bson import ObjectId

from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.users import router, service


def matches(account: dict, query: dict) -> bool:
    return all(
        account.get(key) != value["$ne"] if isinstance(value, dict) else account.get(key) == value
        for key, value in query.items()
    )


class Users:
    def __init__(self, accounts: list[dict]) -> None:
        self.accounts = {account["_id"]: account for account in accounts}

    async def find_one(self, query: dict, *_: object) -> dict | None:
        return next((dict(a) for a in self.accounts.values() if matches(a, query)), None)

    async def update_one(self, query: dict, update: dict) -> None:
        self.accounts[query["_id"]].update(update["$set"])
        await asyncio.sleep(0)


async def test_two_admins_demoting_each_other_at_once_keep_one_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = (
        {"_id": ObjectId(), "role": "admin", "is_active": True, "name": name} for name in "AB"
    )
    users = Users([first, second])
    lock = asyncio.Lock()

    @asynccontextmanager
    async def admin_lock(*_: object, **__: object):
        async with lock:
            yield

    monkeypatch.setattr(router, "users", users)
    monkeypatch.setattr(router, "redis", SimpleNamespace(lock=admin_lock))
    results = await asyncio.gather(
        router._remove_admin(second, first, {"role": "user"}),
        router._remove_admin(first, second, {"role": "user"}),
        return_exceptions=True,
    )
    assert sum(isinstance(result, ApiError) for result in results) == 1
    assert [a["role"] for a in users.accounts.values()].count("admin") == 1


@pytest.mark.parametrize("password", ["", "short"])
async def test_the_first_admin_needs_a_real_password(
    monkeypatch: pytest.MonkeyPatch, password: str
) -> None:
    monkeypatch.setattr(service.settings, "first_admin_email", "admin@example.com")
    monkeypatch.setattr(service.settings, "first_admin_password", password)
    monkeypatch.setattr(service, "users", Users([]))
    with pytest.raises(RuntimeError, match="FIRST_ADMIN_PASSWORD"):
        await service.seed_first_admin()


async def test_a_first_admin_seeded_by_another_process_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(service.settings, "first_admin_email", "admin@example.com")
    monkeypatch.setattr(service.settings, "first_admin_password", "long-enough-password")
    monkeypatch.setattr(service, "users", Users([]))

    async def taken(**_: object) -> dict:
        raise ApiError(409, "EMAIL_TAKEN", "This email is already registered.")

    monkeypatch.setattr(service, "create_user", taken)
    await service.seed_first_admin()
