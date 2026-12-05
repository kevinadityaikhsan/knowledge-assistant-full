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


def admin_accounts(monkeypatch: pytest.MonkeyPatch, accounts: list[dict]) -> Users:
    users = Users(accounts)
    lock = asyncio.Lock()

    @asynccontextmanager
    async def admin_lock(*_: object, **__: object):
        async with lock:
            yield

    monkeypatch.setattr(router, "users", users)
    monkeypatch.setattr(router, "redis", SimpleNamespace(lock=admin_lock))
    return users


async def test_two_admins_demoting_each_other_at_once_keep_one_admin(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    first, second = (
        {"_id": ObjectId(), "role": "admin", "is_active": True, "name": name} for name in "AB"
    )
    users = admin_accounts(monkeypatch, [first, second])
    results = await asyncio.gather(
        router._disable_or_demote(second, first, {"role": "user"}),
        router._disable_or_demote(first, second, {"role": "user"}),
        return_exceptions=True,
    )
    assert sum(isinstance(result, ApiError) for result in results) == 1
    assert [a["role"] for a in users.accounts.values()].count("admin") == 1


async def test_a_disable_decides_on_the_account_as_it_is_under_the_lock(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Read as a regular account, it meanwhile became the admin and demoted the acting one.
    acting = {"_id": ObjectId(), "role": "user", "is_active": True}
    target = {"_id": ObjectId(), "role": "admin", "is_active": True}
    users = admin_accounts(monkeypatch, [acting, target])
    with pytest.raises(ApiError) as refused:
        await router._disable_or_demote(
            {**target, "role": "user"}, {**acting, "role": "admin"}, {"is_active": False}
        )
    assert refused.value.code == "FORBIDDEN"
    assert users.accounts[target["_id"]]["is_active"] is True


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


async def test_admins_have_no_daily_limit_and_accounts_can_have_their_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from unittest.mock import AsyncMock

    from knowledge_assistant.usage import totals

    monkeypatch.setattr(totals.settings, "user_daily_cost_limit_usd", 1.0)
    monkeypatch.setattr(totals, "usage_today", AsyncMock(return_value={"cost_usd": 2.5}))
    admin = {"_id": ObjectId(), "role": "admin", "daily_cost_limit_usd": 0.5}
    default = {"_id": ObjectId(), "role": "user", "daily_cost_limit_usd": None}
    evaluation = {"_id": ObjectId(), "role": "user", "daily_cost_limit_usd": 3.0}
    assert [totals.daily_limit(u) for u in (admin, default, evaluation)] == [None, 1.0, 3.0]
    await totals.check_daily_cap(admin)
    await totals.check_daily_cap(evaluation)
    with pytest.raises(ApiError) as capped:
        await totals.check_daily_cap(default)
    assert capped.value.code == "DAILY_COST_LIMIT_REACHED"
    assert capped.value.details["limit_usd"] == 1.0


async def test_an_admin_sets_an_accounts_limit_and_null_restores_the_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    account = {
        "_id": ObjectId(),
        "email": "eval@example.com",
        "name": "Evaluation",
        "group_id": "default",
        "role": "user",
        "must_change_password": False,
        "suggestion_language": "auto",
        "created_at": service.now(),
        "is_active": True,
        "daily_cost_limit_usd": None,
    }
    users = admin_accounts(monkeypatch, [account])
    admin = {"_id": ObjectId(), "role": "admin", "is_active": True}
    out = await router.update_user(
        str(account["_id"]), router.UserUpdate(daily_cost_limit_usd=3), admin
    )
    assert (
        out["daily_cost_limit_usd"] == 3
        and users.accounts[account["_id"]]["daily_cost_limit_usd"] == 3
    )
    # Another change keeps the limit, and an explicit null restores the default.
    await router.update_user(str(account["_id"]), router.UserUpdate(name="Eval"), admin)
    assert users.accounts[account["_id"]]["daily_cost_limit_usd"] == 3
    body = router.UserUpdate.model_validate({"daily_cost_limit_usd": None})
    out = await router.update_user(str(account["_id"]), body, admin)
    assert out["daily_cost_limit_usd"] is None
    assert users.accounts[account["_id"]]["daily_cost_limit_usd"] is None
    with pytest.raises(ValueError):
        router.UserUpdate(daily_cost_limit_usd=-1)


@pytest.mark.parametrize("value", [False, True, "3.5"])
def test_a_daily_limit_is_a_json_number(value: object) -> None:
    with pytest.raises(ValueError):
        router.UserUpdate.model_validate({"daily_cost_limit_usd": value})


def test_a_daily_limit_of_minus_zero_is_zero() -> None:
    limit = router.UserUpdate(daily_cost_limit_usd=-0.0).daily_cost_limit_usd
    assert limit == 0 and str(limit) == "0.0"
    assert router.UserUpdate(daily_cost_limit_usd=3).daily_cost_limit_usd == 3.0


async def test_an_admin_account_never_holds_a_daily_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    with pytest.raises(ValueError):
        router.UserCreate(email="a@example.com", name="A", role="admin", daily_cost_limit_usd=2)
    member = {
        "_id": ObjectId(),
        "email": "m@example.com",
        "name": "Member",
        "group_id": "default",
        "role": "user",
        "must_change_password": False,
        "suggestion_language": "auto",
        "created_at": service.now(),
        "is_active": True,
        "daily_cost_limit_usd": 2.0,
    }
    users = admin_accounts(monkeypatch, [member])
    admin = {"_id": ObjectId(), "role": "admin", "is_active": True}
    promoted = await router.update_user(str(member["_id"]), router.UserUpdate(role="admin"), admin)
    assert promoted["daily_cost_limit_usd"] is None
    assert users.accounts[member["_id"]]["daily_cost_limit_usd"] is None
    with pytest.raises(ApiError) as refused:
        await router.update_user(
            str(member["_id"]), router.UserUpdate(daily_cost_limit_usd=1), admin
        )
    assert refused.value.code == "INVALID_STATE"
