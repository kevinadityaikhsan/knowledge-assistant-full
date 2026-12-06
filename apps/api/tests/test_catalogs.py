"""Catalog ownership, stable IDs and account assignment boundaries."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId
from fastapi.testclient import TestClient
from pymongo.errors import DuplicateKeyError

from knowledge_assistant.auth.deps import current_user
from knowledge_assistant.main import create_app
from knowledge_assistant.shared import catalog
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.spaces import catalog as space_catalog
from knowledge_assistant.users import router as user_router
from knowledge_assistant.users.router import UserCreate, UserUpdate


async def test_catalog_ids_are_stable_and_names_are_unique() -> None:
    collection = MagicMock()
    collection.insert_one = AsyncMock()
    entry = await catalog.add_entry(collection, catalog.CatalogCreate(name="  Planning  "))
    assert ObjectId.is_valid(entry["id"]) and entry["name"] == "Planning"
    assert collection.insert_one.call_args.args[0]["name_key"] == "planning"
    collection.insert_one.side_effect = DuplicateKeyError("name")
    with pytest.raises(ApiError) as duplicate:
        await catalog.add_entry(collection, catalog.CatalogCreate(name="PLANNING"))
    assert duplicate.value.status == 409
    collection.find_one_and_update = AsyncMock(
        return_value={"_id": entry["id"], "name": "Plans", "description": ""}
    )
    changed = await catalog.edit_entry(collection, entry["id"], catalog.CatalogUpdate(name="Plans"))
    assert changed["id"] == entry["id"] and changed["name"] == "Plans"
    with pytest.raises(ApiError):
        await catalog.edit_entry(collection, "default", catalog.CatalogUpdate(name="Other"))


@pytest.mark.parametrize("path", ["spaces", "groups"])
def test_catalog_writes_require_an_admin(path: str) -> None:
    app = create_app()
    app.dependency_overrides[current_user] = lambda: {"role": "user"}
    client = TestClient(app, raise_server_exceptions=False)
    assert client.post(f"/api/v1/{path}", json={"name": "Other"}).status_code == 403
    assert client.patch(f"/api/v1/{path}/default", json={"description": "Other"}).status_code == 403
    assert client.delete(f"/api/v1/{path}/other").status_code == 403
    app.dependency_overrides.clear()


@pytest.mark.parametrize(
    ("documents", "chats", "code"),
    [(1, 0, "IN_USE"), (0, 1, "IN_USE"), (0, 0, None)],
)
async def test_a_space_is_deleted_only_once_no_document_or_chat_uses_it(
    monkeypatch: pytest.MonkeyPatch, documents: int, chats: int, code: str | None
) -> None:
    from knowledge_assistant.spaces import router as space_router

    entries = MagicMock(find_one=AsyncMock(return_value={"_id": "s1"}), delete_one=AsyncMock())
    monkeypatch.setattr(space_router, "spaces", entries)
    monkeypatch.setattr(
        space_router.documents, "count_documents", AsyncMock(return_value=documents)
    )
    monkeypatch.setattr(space_router.chatrooms, "count_documents", AsyncMock(return_value=chats))
    if code:
        with pytest.raises(ApiError) as refused:
            await space_router.delete_space("s1", {})
        assert refused.value.code == code
        entries.delete_one.assert_not_awaited()
    else:
        await space_router.delete_space("s1", {})
        entries.delete_one.assert_awaited_once_with({"_id": "s1"})


async def test_default_and_groups_with_members_are_kept(monkeypatch: pytest.MonkeyPatch) -> None:
    from knowledge_assistant.users import groups as group_router

    entries = MagicMock(find_one=AsyncMock(return_value={"_id": "g1"}), delete_one=AsyncMock())
    monkeypatch.setattr(group_router, "groups", entries)
    monkeypatch.setattr(group_router.users, "count_documents", AsyncMock(return_value=1))
    with pytest.raises(ApiError, match="Move the group"):
        await group_router.delete_group("g1", {})
    with pytest.raises(ApiError, match="Default"):
        await group_router.delete_group("default", {})
    entries.delete_one.assert_not_awaited()


def test_space_validation_runs_after_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = AsyncMock()
    monkeypatch.setattr(space_catalog.spaces, "find_one", lookup)
    client = TestClient(create_app(), raise_server_exceptions=False)
    for path in ("/spaces/missing/graph", "/spaces/missing/facts", "/groups"):
        assert client.get(f"/api/v1{path}").status_code == 401
    lookup.assert_not_awaited()


async def test_a_chat_searches_the_spaces_named_or_every_space(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    collection = MagicMock()
    collection.find.return_value.to_list = AsyncMock(return_value=[{"_id": "default"}])
    monkeypatch.setattr(space_catalog, "spaces", collection)
    assert await space_catalog.searched_spaces(["default", "default"]) == ["default"]
    with pytest.raises(ApiError) as unknown:
        await space_catalog.searched_spaces(["default", "missing"])
    assert unknown.value.status == 404
    every = [{"_id": "default"}, {"_id": "finance"}]
    collection.find.return_value.to_list = AsyncMock(return_value=every)
    for nothing in (None, []):
        assert await space_catalog.searched_spaces(nothing) == ["default", "finance"]
    assert collection.find.call_args.args[0] == {}


async def test_user_creation_and_assignment_require_an_existing_group(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert UserCreate(email="person@example.com", name="Person").group_id == "default"
    assert "space_id" not in UserCreate.model_fields
    lookup = AsyncMock(side_effect=ApiError(404, "NOT_FOUND", "Not found."))
    create = AsyncMock()
    write = AsyncMock()
    monkeypatch.setattr(user_router, "require_entry", lookup)
    monkeypatch.setattr(user_router, "create_user", create)
    monkeypatch.setattr(
        user_router, "_find_user", AsyncMock(return_value={"_id": ObjectId(), "role": "user"})
    )
    monkeypatch.setattr(user_router.users, "update_one", write)
    admin = {"_id": ObjectId()}
    with pytest.raises(ApiError):
        await user_router.add_user(
            UserCreate(email="person@example.com", name="Person", group_id="missing"), admin
        )
    with pytest.raises(ApiError):
        await user_router.update_user(str(ObjectId()), UserUpdate(group_id="missing"), admin)
    create.assert_not_awaited()
    write.assert_not_awaited()
