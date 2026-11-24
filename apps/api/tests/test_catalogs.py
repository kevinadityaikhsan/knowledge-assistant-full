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
    app.dependency_overrides.clear()


def test_space_validation_runs_after_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    lookup = AsyncMock()
    monkeypatch.setattr(space_catalog.spaces, "find_one", lookup)
    client = TestClient(create_app(), raise_server_exceptions=False)
    for path in ("/spaces/missing/graph", "/spaces/missing/facts", "/groups"):
        assert client.get(f"/api/v1{path}").status_code == 401
    lookup.assert_not_awaited()


async def test_unknown_spaces_are_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    collection = MagicMock()
    collection.find.return_value.to_list = AsyncMock(return_value=[{"_id": "default"}])
    monkeypatch.setattr(space_catalog, "spaces", collection)
    await space_catalog.validate_spaces(["default", "default"])
    with pytest.raises(ApiError) as unknown:
        await space_catalog.validate_spaces(["default", "missing"])
    assert unknown.value.status == 404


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
