from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import coverage
from knowledge_assistant.insights import router
from knowledge_assistant.shared.time import now


@pytest.mark.parametrize("failed", [False, True])
async def test_coverage_records_returned_usage_even_when_validation_fails(
    monkeypatch: pytest.MonkeyPatch,
    failed: bool,
) -> None:
    async def invoke(prompt: list, config: dict) -> coverage.Coverage:
        config["callbacks"][0].cost = 0.01
        if failed:
            raise ValueError("Invalid model output")
        return coverage.Coverage(level="none", missing="Approval threshold")

    model = SimpleNamespace(ainvoke=invoke)
    monkeypatch.setattr(
        coverage,
        "chat_model",
        lambda _: SimpleNamespace(with_structured_output=lambda *a, **kw: model),
    )
    room_update, message_update = AsyncMock(), AsyncMock()
    monkeypatch.setattr(coverage, "chatrooms", SimpleNamespace(update_one=room_update))
    monkeypatch.setattr(coverage, "messages", SimpleNamespace(update_one=message_update))
    room, message = ObjectId(), ObjectId()
    await coverage.check_coverage(room, message, "Question", "Answer")
    usage = {"$inc": {"usage.input_tokens": 0, "usage.output_tokens": 0, "usage.cost_usd": 0.01}}
    # The answer carries the cost too, so account totals and the daily cap include it.
    assert room_update.await_args.args == ({"_id": room}, usage)
    assert message_update.await_args_list[0].args == ({"_id": message}, usage)
    assert message_update.await_count == (1 if failed else 2)


@pytest.mark.parametrize("feedback", [False, True])
async def test_insights_read_only_required_fields_and_keep_anonymous_results(
    monkeypatch: pytest.MonkeyPatch,
    feedback: bool,
) -> None:
    stamp = now()
    record = {
        "_id": ObjectId(),
        "user_id": ObjectId(),
        "chatroom_id": ObjectId(),
        "created_at": stamp,
        "question": "Who approves this?",
        "status": "completed",
        "coverage": {"level": "none", "missing": "Approval"},
        "content": "Not covered.",
        "citations": [],
        "space_ids": ["finance"],
        "feedback": {"rating": "up", "at": stamp},
        "visualization": {"activities": [{"content": "Executable source"}]},
        "visualization_sources": [{"text": "Private excerpts"}],
        "usage": {"cost_usd": 1},
    }
    captured = {}

    class Cursor:
        def sort(self, *order: object) -> "Cursor":
            return self

        def limit(self, count: int) -> "Cursor":
            assert count == router.SCANNED
            return self

        async def to_list(self) -> list[dict]:
            return [{key: value for key, value in record.items() if key in captured["fields"]}]

    def find(query: dict, fields: dict) -> Cursor:
        captured.update(query=query, fields={"_id": 1, **fields})
        return Cursor()

    monkeypatch.setattr(router, "messages", SimpleNamespace(find=find))
    monkeypatch.setattr(router, "document_statuses", AsyncMock(return_value={}))
    result = (
        await router.rated_answers({}, "up", "finance", 30)
        if feedback
        else await router.knowledge_gaps({}, "finance", 30)
    )
    assert result[0]["question"] == record["question"]
    assert captured["query"]["space_ids"] == "finance"
    assert (
        not {"visualization", "visualization_sources", "usage", "user_id"}
        & captured["fields"].keys()
    )
    assert not {"user_id", "visualization", "visualization_sources", "usage"} & result[0].keys()
    if feedback:
        assert captured["query"]["feedback.rating"] == "up"
    else:
        assert result[0]["count"] == 1 and result[0]["kind"] == "none"


async def test_question_lookup_orders_messages_saved_in_the_same_millisecond(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    message = {"_id": ObjectId(), "chatroom_id": ObjectId(), "created_at": now()}
    find = AsyncMock(return_value={"content": "Original question"})
    monkeypatch.setattr(router, "messages", SimpleNamespace(find_one=find))
    assert await router._question(message) == "Original question"
    assert find.await_args.args[0]["$or"][1] == {
        "created_at": message["created_at"],
        "_id": {"$lt": message["_id"]},
    }
    assert find.await_args.args[1] == {"content": 1}
