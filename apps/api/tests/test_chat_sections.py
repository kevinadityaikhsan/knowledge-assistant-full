from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from pydantic import ValidationError

from knowledge_assistant.chat import router as chat_router
from knowledge_assistant.chatrooms import router, sections, service
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.pricing import zero_usage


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
    ids = service.section_ids(owner)[::-1]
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
    assert service.current_section({"section_id": section_id}, {"chat_sections": []}) is None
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
    assert captured["section_id"] == {"$nin": service.section_ids(owner)}
    assert captured["$or"][1] == {"updated_at": stamp, "_id": {"$lt": anchor["_id"]}}
    await router.list_chatrooms(owner, 2, q=" 50% (net) ")
    assert captured["title"] == {"$regex": r"50%\ \(net\)", "$options": "i"}
    find_one.return_value = None
    with pytest.raises(ApiError):
        await router.list_chatrooms(owner, 2, "recent", str(ObjectId()))


@pytest.mark.parametrize("limited", [True, False])
async def test_a_document_limited_chat_takes_its_spaces_from_its_documents(
    monkeypatch: pytest.MonkeyPatch, owner: dict, limited: bool
) -> None:
    documents = [{"id": str(ObjectId()), "filename": "Policy.pdf", "space_id": "finance"}]
    room = {
        "_id": ObjectId(),
        "title": "Chat",
        "space_ids": ["finance"],
        "documents": documents if limited else [],
        "usage": zero_usage(),
        "created_at": now(),
        "updated_at": now(),
        "last_message_at": None,
    }
    monkeypatch.setattr(router, "get_owned_chatroom", AsyncMock(return_value=room))
    monkeypatch.setattr(router, "searched_spaces", AsyncMock(side_effect=lambda ids: ids))
    update = AsyncMock(return_value=SimpleNamespace(matched_count=1))
    monkeypatch.setattr(router, "chatrooms", SimpleNamespace(update_one=update))
    change = router.ChatroomUpdate(space_ids=["hr"])
    if limited:
        with pytest.raises(ApiError) as conflict:
            await router.update_chatroom(str(room["_id"]), change, owner)
        assert conflict.value.code == "DOCUMENT_SCOPE_ACTIVE"
        update.assert_not_awaited()
    else:
        await router.update_chatroom(str(room["_id"]), change, owner)
        # A limit set meanwhile makes the write miss instead of mixing spaces and documents.
        assert update.await_args.args[0]["documents"] == []


async def test_only_completed_answers_in_open_chats_can_be_rated(
    monkeypatch: pytest.MonkeyPatch, owner: dict
) -> None:
    answer = {"_id": ObjectId(), "chatroom_id": ObjectId()}
    find = AsyncMock(return_value=None)
    monkeypatch.setattr(service, "messages", SimpleNamespace(find_one=find))
    with pytest.raises(ApiError) as missing:
        await service.completed_answer(str(answer["_id"]), owner)
    assert missing.value.status == 404
    assert find.await_args.args[0]["status"] == "completed"
    find.return_value = answer
    monkeypatch.setattr(
        service, "get_owned_chatroom", AsyncMock(side_effect=ApiError(404, "X", ""))
    )
    with pytest.raises(ApiError):
        await service.completed_answer(str(answer["_id"]), owner)


async def test_an_unusable_selected_view_is_refused_before_the_stream_starts(
    monkeypatch: pytest.MonkeyPatch, owner: dict
) -> None:
    room = {"_id": ObjectId()}
    limited, lock = AsyncMock(), AsyncMock()
    monkeypatch.setattr(chat_router, "get_owned_chatroom", AsyncMock(return_value=room))
    monkeypatch.setattr(
        chat_router.visuals,
        "context",
        AsyncMock(side_effect=ApiError(409, "SOURCES_CHANGED", "Inactive evidence.")),
    )
    monkeypatch.setattr(chat_router.rate_limit, "hit", limited)
    monkeypatch.setattr(chat_router, "acquire_answer_lock", lock)
    message = chat_router.MessageCreate(content="Shorter labels", visualization_id=str(ObjectId()))
    with pytest.raises(ApiError) as refused:
        await chat_router.answer_response(str(room["_id"]), message, owner)
    assert refused.value.code == "SOURCES_CHANGED"
    limited.assert_not_awaited()
    lock.assert_not_awaited()


async def test_the_answer_reads_its_selected_view_once_it_holds_the_chat(
    monkeypatch: pytest.MonkeyPatch, owner: dict
) -> None:
    room = {"_id": ObjectId()}
    used = []

    def answer(*args: object) -> object:
        used.append(args[-1])
        return iter(())

    monkeypatch.setattr(chat_router, "get_owned_chatroom", AsyncMock(return_value=room))
    # The view changed between the early check and the moment the answer took the chat.
    monkeypatch.setattr(
        chat_router.visuals,
        "context",
        AsyncMock(side_effect=[{"read": "early"}, {"read": "locked"}]),
    )
    monkeypatch.setattr(chat_router.rate_limit, "hit", AsyncMock())
    monkeypatch.setattr(chat_router, "check_daily_cap", AsyncMock())
    monkeypatch.setattr(chat_router, "acquire_answer_lock", AsyncMock(return_value="owner"))
    monkeypatch.setattr(chat_router, "answer_events", answer)
    message = chat_router.MessageCreate(content="Shorter labels", visualization_id=str(ObjectId()))
    await chat_router.answer_response(str(room["_id"]), message, owner)
    assert used == [{"read": "locked"}]


def test_history_reads_every_field_its_messages_show() -> None:
    from knowledge_assistant.chatrooms.views import MESSAGE_FIELDS, message_out

    stored = {
        "_id": ObjectId(),
        "chatroom_id": ObjectId(),
        "role": "assistant",
        "content": "Revenue rose [1].",
        "created_at": now(),
        "status": "completed",
        "space_ids": ["finance"],
        "language": "en",
        "citations": [],
        "usage": {"cost_usd": 0.01, "input_tokens": 10, "output_tokens": 5},
        "latency": {"first_token_ms": 1, "total_ms": 2},
        "reasoning_effort": "low",
        "feedback": None,
        "suggestions": ["Why?"],
        "topics": [{"id": "e", "space_id": "finance", "name": "Revenue", "type": "concept"}],
        "parts": [{"type": "text", "id": "t", "text": "Revenue rose [1]."}],
        "user_message_id": str(ObjectId()),
        "visualization_parent_id": str(ObjectId()),
        "visualization_root_id": str(ObjectId()),
        "visualization_error": None,
        "visualization": {
            "title": "Revenue",
            "activities": [{"id": "a", "content": {"html": "x"}}],
        },
        "visualization_sources": [{"document_id": "d"}],
        "question": "Show revenue",
    }
    # What MongoDB returns for history's projection of the stored message.
    projected = {key: stored[key] for key in ("_id", *MESSAGE_FIELDS) if key in stored}
    projected["visualization"] = {"activities": [{"id": "a"}]}
    assert message_out(projected, {}) == message_out(stored, {})
