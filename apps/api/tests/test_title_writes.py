from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import stream


@pytest.mark.parametrize("generated", ["Generated title", None])
async def test_a_manual_rename_during_an_answer_wins(
    monkeypatch: pytest.MonkeyPatch, generated: str | None
) -> None:
    snapshot = {
        "_id": ObjectId(),
        "title": "New chat",
        "title_source": "auto",
        "space_ids": ["finance"],
    }
    current = {**snapshot, "title": "Chosen title", "title_source": "user"}
    usage_writes = []

    async def update(query: dict, changes: dict) -> None:
        if "$inc" in changes:
            usage_writes.append(changes["$inc"])
        if all(current.get(key) == value for key, value in query.items()):
            current.update(changes["$set"])

    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(update_one=update))
    monkeypatch.setattr(
        stream,
        "messages",
        SimpleNamespace(insert_one=AsyncMock(return_value=SimpleNamespace(inserted_id=ObjectId()))),
    )
    run = stream.AnswerRun(snapshot, {"_id": ObjectId()}, "First question", None)
    run.tracker.cost = 0.01
    await run.save(generated)
    assert (current["title"], current["title_source"]) == ("Chosen title", "user")
    assert len(usage_writes) == 1 and usage_writes[0]["usage.cost_usd"] == 0.01


async def test_a_user_title_equal_to_the_default_is_not_replaced_by_the_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = {
        "_id": ObjectId(),
        "title": "New chat",
        "title_source": "user",
        "space_ids": ["finance"],
    }
    write = AsyncMock()
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(update_one=write))
    monkeypatch.setattr(
        stream,
        "messages",
        SimpleNamespace(insert_one=AsyncMock(return_value=SimpleNamespace(inserted_id=ObjectId()))),
    )
    await stream.AnswerRun(room, {"_id": ObjectId()}, "First question", None).save(None)
    assert write.await_count == 1
    assert "title" not in write.await_args.args[1]["$set"]


async def test_an_optional_title_write_failure_does_not_lose_the_saved_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room = {
        "_id": ObjectId(),
        "title": "New chat",
        "title_source": "auto",
        "space_ids": ["finance"],
    }
    message_id = ObjectId()
    write = AsyncMock(side_effect=[None, RuntimeError("Title write failed")])
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(update_one=write))
    monkeypatch.setattr(
        stream,
        "messages",
        SimpleNamespace(insert_one=AsyncMock(return_value=SimpleNamespace(inserted_id=message_id))),
    )
    saved = await stream.AnswerRun(room, {"_id": ObjectId()}, "First question", None).save(
        "New title"
    )
    assert saved == str(message_id)


async def test_suggestion_history_failure_does_not_lose_a_completed_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def broken_history() -> AsyncIterator[dict]:
        raise RuntimeError("History unavailable")
        yield

    room = {"_id": ObjectId(), "title_source": "user", "space_ids": ["finance"]}
    message_id = ObjectId()
    insert = AsyncMock(return_value=SimpleNamespace(inserted_id=message_id))
    update = AsyncMock()
    cursor = MagicMock()
    cursor.__aiter__.side_effect = broken_history
    cursor.close = AsyncMock()

    async def pick(citations: list, asked: AsyncIterator[str], language: str) -> list:
        return [question async for question in asked]

    monkeypatch.setattr(stream, "next_questions", pick)
    monkeypatch.setattr(stream, "build_citations", lambda *_: [{"document_id": "document"}])
    monkeypatch.setattr(
        stream, "messages", SimpleNamespace(find=lambda *_: cursor, insert_one=insert)
    )
    monkeypatch.setattr(stream, "chatrooms", SimpleNamespace(update_one=update))
    run = stream.AnswerRun(room, {"_id": ObjectId()}, "Question", None)
    run.parts = ["Completed answer"]
    run.status = "completed"
    run.tracker.cost = 0.01
    assert await run.save(None) == str(message_id)
    saved = insert.await_args.args[0]
    assert saved["content"] == "Completed answer" and saved["suggestions"] == []
    assert saved["usage"]["cost_usd"] == 0.01
    assert update.await_args.args[1]["$inc"]["usage.cost_usd"] == 0.01
    cursor.close.assert_awaited_once()
