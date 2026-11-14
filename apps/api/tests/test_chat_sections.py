from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from pydantic import ValidationError

from knowledge_assistant.chatrooms import router, sections
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now


@pytest.fixture
def owner() -> dict:
    return {
        "_id": ObjectId(),
        "chat_sections": [
            {"id": str(ObjectId()), "name": "Finance"},
            {"id": str(ObjectId()), "name": "Policies"},
        ],
    }


async def test_order_is_complete_owned_and_compare_and_swap(
    monkeypatch: pytest.MonkeyPatch,
    owner: dict,
) -> None:
    update = AsyncMock(return_value=SimpleNamespace(matched_count=1))
    monkeypatch.setattr(sections, "users", SimpleNamespace(update_one=update))
    ids = sections.section_ids(owner)[::-1]
    assert (await sections.order_sections(sections.SectionOrder(ids=ids), owner))["items"] == owner[
        "chat_sections"
    ][::-1]
    assert update.await_args.args[0] == {
        "_id": owner["_id"],
        "chat_sections": owner["chat_sections"],
    }
    with pytest.raises(ApiError) as invalid:
        await sections.order_sections(sections.SectionOrder(ids=[str(ObjectId())]), owner)
    assert invalid.value.status == 409
    update.return_value.matched_count = 0
    with pytest.raises(ApiError):
        await sections.order_sections(sections.SectionOrder(ids=ids), owner)
    with pytest.raises(ValidationError):
        sections.SectionOrder(ids=[ids[0], ids[0]])


async def test_deletion_unassigns_only_owned_chats_and_interrupted_cleanup_is_visible(
    monkeypatch: pytest.MonkeyPatch,
    owner: dict,
) -> None:
    update = AsyncMock(return_value=SimpleNamespace(matched_count=1))
    cleanup = AsyncMock(side_effect=ConnectionError("Interrupted cleanup"))
    monkeypatch.setattr(sections, "users", SimpleNamespace(update_one=update))
    monkeypatch.setattr(sections, "chatrooms", SimpleNamespace(update_many=cleanup))
    section_id = owner["chat_sections"][0]["id"]
    with pytest.raises(ConnectionError):
        await sections.delete_section(section_id, owner)
    assert cleanup.await_args.args[0] == {"user_id": owner["_id"], "section_id": section_id}
    assert sections.current_section({"section_id": section_id}, {"chat_sections": []}) is None
    update.return_value.matched_count = 0
    with pytest.raises(ApiError) as missing:
        await sections.rename_section(section_id, sections.SectionBody(name="New"), owner)
    assert missing.value.status == 404


async def test_moving_a_chat_does_not_change_recency_and_checks_section_ownership(
    monkeypatch: pytest.MonkeyPatch,
    owner: dict,
) -> None:
    exists = AsyncMock(return_value=False)
    monkeypatch.setattr(router, "has_section", exists)
    section_id = owner["chat_sections"][0]["id"]
    with pytest.raises(ApiError):
        await router.room_changes(router.ChatroomUpdate(section_id=section_id), owner)
    exists.return_value = True
    assert await router.room_changes(router.ChatroomUpdate(section_id=section_id), owner) == {
        "section_id": section_id
    }
    assert await router.room_changes(router.ChatroomUpdate(section_id=None), owner) == {
        "section_id": None
    }


async def test_section_deleted_during_move_returns_chat_to_recent(
    monkeypatch: pytest.MonkeyPatch,
    owner: dict,
) -> None:
    room = {"_id": ObjectId()}
    section_id = owner["chat_sections"][0]["id"]
    monkeypatch.setattr(router, "get_owned_chatroom", AsyncMock(return_value=room))
    monkeypatch.setattr(router, "has_section", AsyncMock(side_effect=[True, False]))
    update = AsyncMock(return_value=SimpleNamespace(matched_count=1))
    monkeypatch.setattr(router, "chatrooms", SimpleNamespace(update_one=update))
    with pytest.raises(ApiError) as changed:
        await router.update_chatroom(
            str(room["_id"]), router.ChatroomUpdate(section_id=section_id), owner
        )
    assert changed.value.code == "SECTIONS_CHANGED"
    assert update.await_args.args[0]["section_id"] == section_id
    assert update.await_args.args[1] == {"$set": {"section_id": None}}


async def test_recent_page_uses_owned_cursor_and_deterministic_order(
    monkeypatch: pytest.MonkeyPatch,
    owner: dict,
) -> None:
    stamp = now()
    anchor = {"_id": ObjectId(), "updated_at": stamp}
    captured = {}

    class Cursor:
        def sort(self, order: list) -> "Cursor":
            assert order == [("updated_at", -1), ("_id", -1)]
            return self

        def limit(self, count: int) -> "Cursor":
            assert count == 3
            return self

        async def to_list(self) -> list:
            return []

    def find(query: dict) -> Cursor:
        captured.update(query)
        return Cursor()

    find_one = AsyncMock(return_value=anchor)
    monkeypatch.setattr(router, "chatrooms", SimpleNamespace(find=find, find_one=find_one))
    assert await router.list_chatrooms(owner, 2, "recent", str(anchor["_id"])) == {
        "items": [],
        "has_more": False,
    }
    assert find_one.await_args.args[0]["user_id"] == owner["_id"]
    assert captured["section_id"] == {"$nin": sections.section_ids(owner)}
    assert captured["$or"][1] == {"updated_at": stamp, "_id": {"$lt": anchor["_id"]}}
    find_one.return_value = None
    with pytest.raises(ApiError):
        await router.list_chatrooms(owner, 2, "recent", str(ObjectId()))
