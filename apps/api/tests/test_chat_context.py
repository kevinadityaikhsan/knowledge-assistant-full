from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from bson import ObjectId
from langgraph.graph import END, START, StateGraph

from knowledge_assistant.chat import memory
from knowledge_assistant.chat.graph import ChatState, prepare
from knowledge_assistant.clients import llm
from knowledge_assistant.clients.mock_llm import respond
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.fixture
def context(monkeypatch: pytest.MonkeyPatch) -> SimpleNamespace:
    at = datetime(2026, 11, 14, tzinfo=UTC)
    room = {"_id": ObjectId(), "memory": memory.empty_memory()}
    records: list[dict] = []
    queries = []
    closed = []

    class Cursor:
        def __init__(self, query: dict) -> None:
            self.query = query

        def sort(self, keys: list) -> "Cursor":
            assert keys == [("created_at", 1), ("_id", 1)]
            return self

        def batch_size(self, size: int) -> "Cursor":
            assert size == 64
            return self

        async def close(self) -> None:
            closed.append(True)

        async def __aiter__(self):
            after = self.query.get("$or", [{}, {}])[1].get("_id", {}).get("$gt")
            excluded = self.query.get("_id", {}).get("$ne")
            for record in records:
                if record["_id"] != excluded and (after is None or record["_id"] > after):
                    yield record

    def find(query: dict, projection: dict) -> Cursor:
        queries.append(query)
        assert "visualization.activities.content.state" in projection
        return Cursor(query)

    async def update(query: dict, changes: dict) -> None:
        assert query["memory.through_id"] == room["memory"]["through_id"]
        room.update(changes["$set"])

    updates = AsyncMock(side_effect=update)
    monkeypatch.setattr(memory, "messages", SimpleNamespace(find=find))
    monkeypatch.setattr(
        memory,
        "chatrooms",
        SimpleNamespace(update_one=updates, find_one=AsyncMock(side_effect=lambda _: room.copy())),
    )
    monkeypatch.setattr(memory.settings, "chat_compaction_tokens", 4096)
    return SimpleNamespace(
        room=room, records=records, at=at, queries=queries, updates=updates, closed=closed
    )


def append_turn(context: SimpleNamespace, length: int) -> None:
    for role in ("user", "assistant"):
        context.records.append(
            {"_id": ObjectId(), "created_at": context.at, "role": role, "content": "x" * length}
        )


async def test_short_turns_keep_full_context_without_compaction(context: SimpleNamespace) -> None:
    for _ in range(20):
        append_turn(context, 40)
    progress = MagicMock()
    summary, history = await memory.recall(context.room, context.records[-2]["_id"], progress)
    assert summary == "" and len(history) == 39
    progress.assert_not_called()
    context.updates.assert_not_awaited()
    assert context.queries[0]["_id"] == {"$ne": context.records[-2]["_id"]}
    assert context.closed


async def test_compaction_preserves_recent_whole_turns_and_equal_time_cursor(
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for _ in range(10):
        append_turn(context, 1800)
    summarize = AsyncMock(return_value="The user prefers monthly comparisons in IDR.")
    monkeypatch.setattr(memory, "_summarize", summarize)
    progress = MagicMock()
    summary, history = await memory.recall(context.room, None, progress)
    assert summary.startswith("The user prefers") and history
    assert memory.tokens(history) < 4096
    assert history[0][0] == "human" and history[-1][0] == "ai"
    boundaries = [call.args[1][-1][-1]["_id"] for call in summarize.await_args_list]
    assert boundaries == sorted(set(boundaries))
    assert context.room["memory"]["through_id"] == boundaries[-1]
    assert all(
        turn[-1]["role"] == "assistant"
        for call in summarize.await_args_list
        for turn in call.args[1]
    )
    assert progress.call_count == summarize.await_count


async def test_failed_compaction_never_advances_the_summary_cursor(
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    append_turn(context, 9000)
    monkeypatch.setattr(memory, "_summarize", AsyncMock(side_effect=ValueError("Invalid summary")))
    with pytest.raises(ValueError, match="Invalid summary"):
        await memory.recall(context.room, None, MagicMock())
    context.updates.assert_not_awaited()
    assert context.room["memory"] == memory.empty_memory()
    assert context.closed


@pytest.mark.parametrize("text,reason", [("", "stop"), ("partial", "length"), ("x" * 7000, "stop")])
async def test_invalid_summary_is_rejected(
    monkeypatch: pytest.MonkeyPatch,
    text: str,
    reason: str,
) -> None:
    model = MagicMock()
    model.bind.return_value.ainvoke = AsyncMock(
        return_value=SimpleNamespace(text=text, response_metadata={"finish_reason": reason})
    )
    monkeypatch.setattr(memory, "chat_model", lambda _: model)
    with pytest.raises(ValueError):
        await memory._summarize("", [[{"role": "user", "content": "Question"}]])


def test_history_describes_a_visual_by_its_state_and_never_by_its_code() -> None:
    drawn = {"task": "compare", "x": "region", "y": ["revenue_2024"], "items": ["North", "South"]}
    _, text = memory.context_message(
        {
            "_id": ObjectId(),
            "role": "assistant",
            "content": "Chart [1]",
            "visualization": {
                "title": "Revenue",
                "activities": [
                    {"activityType": "knowledge-figure", "content": {"state": drawn}},
                    {"activityType": "open-generative-ui", "content": {"html": "PRIVATE CODE"}},
                ],
            },
        }
    )
    assert "revenue_2024" in text and "South" in text and "Revenue" in text
    assert "PRIVATE CODE" not in text
    assert memory.context_message(
        {"role": "assistant", "status": "failed", "content": "Partial"}
    ) == ("ai", "Incomplete assistant answer: Partial")


async def test_compaction_streams_progress_and_inherits_answer_usage(
    context: SimpleNamespace,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    append_turn(context, 9000)
    monkeypatch.setattr(
        "knowledge_assistant.chat.graph.space_catalog",
        AsyncMock(return_value={"default": {"name": "Default"}}),
    )
    builder = StateGraph(ChatState)
    builder.add_node("prepare", prepare)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", END)
    tracker = UsageTracker()
    async with httpx.AsyncClient(transport=httpx.MockTransport(respond)) as client:
        monkeypatch.setattr(llm, "http_client", lambda _: client)
        events = [
            event
            async for event in builder.compile().astream(
                {"chatroom_id": str(context.room["_id"]), "context_memory": memory.empty_memory()},
                stream_mode="custom",
                config={"callbacks": [tracker]},
            )
        ]
    assert events[0]["data"]["step"] == "compacting"
    assert events[0]["data"]["estimated_tokens"] >= 4096
    assert tracker.input_tokens > 0 and tracker.output_tokens > 0 and tracker.cost > 0
    context.updates.assert_awaited_once()
