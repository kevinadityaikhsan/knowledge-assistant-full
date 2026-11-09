import asyncio
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import memory
from knowledge_assistant.usage.tracker import UsageTracker


@pytest.mark.parametrize("covered", [False, True])
async def test_concurrent_folds_count_both_calls_and_commit_one_summary(
    monkeypatch: pytest.MonkeyPatch, covered: bool
) -> None:
    at = datetime(2026, 11, 9, tzinfo=UTC)
    boundary = ObjectId()
    found = [
        {"_id": ObjectId(), "created_at": at, "role": role, "content": "Turn"}
        for _ in range(5)
        for role in ("user", "assistant")
    ]
    cursor = MagicMock()
    cursor.sort.return_value.limit.return_value.to_list = AsyncMock(
        side_effect=[found, found, [], []]
    )
    monkeypatch.setattr(memory, "messages", SimpleNamespace(find=lambda *_: cursor))
    state = {"_id": ObjectId(), "memory": memory.empty_memory()}
    if covered:
        state["memory"].update(through=at, through_id=boundary)
    cost = 0.0
    commits = 0

    async def snapshot(_: dict) -> dict:
        return {**state, "memory": dict(state["memory"])}

    async def update(query: dict, change: dict) -> None:
        nonlocal cost, commits
        if "$inc" in change:
            cost += change["$inc"]["usage.cost_usd"]
        elif all(
            query.get(f"memory.{key}") == state["memory"].get(key)
            for key in ("through", "through_id")
        ):
            state.update(change["$set"])
            commits += 1

    monkeypatch.setattr(memory, "chatrooms", SimpleNamespace(find_one=snapshot, update_one=update))
    both_started = asyncio.Event()
    calls = 0

    async def summarize(_: str, turns: list, tracker: UsageTracker) -> str:
        nonlocal calls
        assert len(turns) == 3
        calls += 1
        if calls == 2:
            both_started.set()
        await asyncio.wait_for(both_started.wait(), 2)
        tracker.cost = 0.01
        return "Summary"

    monkeypatch.setattr(memory, "_summarize", summarize)
    await asyncio.gather(memory._fold(state["_id"]), memory._fold(state["_id"]))
    assert cost == 0.02 and commits == 1
    assert state["memory"]["through_id"] == found[5]["_id"]


async def test_failed_fold_records_returned_usage_without_advancing_memory(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cursor = MagicMock()
    cursor.sort.return_value.limit.return_value.to_list = AsyncMock(
        return_value=[{"role": "user"}] * 5
    )
    monkeypatch.setattr(memory, "messages", SimpleNamespace(find=lambda *_: cursor))
    room = {"_id": ObjectId(), "memory": memory.empty_memory()}
    update = AsyncMock()
    monkeypatch.setattr(
        memory,
        "chatrooms",
        SimpleNamespace(find_one=AsyncMock(return_value=room), update_one=update),
    )

    async def fail(_: str, turns: list, tracker: UsageTracker) -> str:
        tracker.cost = 0.01
        raise RuntimeError("Invalid summary")

    monkeypatch.setattr(memory, "_summarize", fail)
    await memory.fold(room["_id"])
    update.assert_awaited_once()
    assert update.await_args.args[0] == {"_id": room["_id"]}
    assert update.await_args.args[1]["$inc"]["usage.cost_usd"] == 0.01


async def test_fold_coalesces_triggers_and_drains_bounded_prefixes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    at = datetime(2026, 11, 9, tzinfo=UTC)
    room = {"_id": ObjectId(), "memory": memory.empty_memory()}
    found: list[dict] = []

    def append_turns(count: int) -> None:
        for _ in range(count):
            found.extend(
                {"_id": ObjectId(), "created_at": at, "role": role, "content": "Turn"}
                for role in ("user", "assistant")
            )

    append_turns(5)

    def find(query: dict, projection: dict) -> MagicMock:
        assert set(projection) == {"created_at", "role", "content"}
        after = query.get("$or", [{}, {}])[1].get("_id", {}).get("$gt")
        remaining = [item for item in found if after is None or item["_id"] > after]
        cursor = MagicMock()
        cursor.sort.return_value.limit.side_effect = lambda n: SimpleNamespace(
            to_list=AsyncMock(return_value=remaining[:n])
        )
        return cursor

    async def snapshot(_: dict) -> dict:
        return {**room, "memory": dict(room["memory"])}

    cost = 0.0

    async def update(query: dict, changes: dict) -> None:
        nonlocal cost
        if "$inc" in changes:
            cost += changes["$inc"]["usage.cost_usd"]
        else:
            room.update(changes["$set"])

    monkeypatch.setattr(memory, "messages", SimpleNamespace(find=find))
    monkeypatch.setattr(memory, "chatrooms", SimpleNamespace(find_one=snapshot, update_one=update))
    started, release = asyncio.Event(), asyncio.Event()
    prefixes = []

    async def summarize(_: str, turns: list, tracker: UsageTracker) -> str:
        assert sum(map(len, turns)) <= memory.FOLD_BATCH_MESSAGES
        prefixes.append(turns[-1][-1]["_id"])
        if len(prefixes) == 1:
            started.set()
            await release.wait()
        tracker.cost = 0.01
        return "Summary"

    monkeypatch.setattr(memory, "_summarize", summarize)
    first = asyncio.create_task(memory.fold(room["_id"]))
    await asyncio.wait_for(started.wait(), 2)
    append_turns(15)
    await memory.fold(room["_id"])
    release.set()
    await first
    assert len(prefixes) == 4 and prefixes == sorted(set(prefixes))
    assert cost == 0.04 and room["memory"]["through_id"] == found[-5]["_id"]
    assert room["_id"] not in memory._folds


@pytest.mark.parametrize("has_id", [False, True])
async def test_recall_bounds_the_query_and_orders_equal_time_messages(
    monkeypatch: pytest.MonkeyPatch, has_id: bool
) -> None:
    at, boundary = datetime(2026, 11, 9, tzinfo=UTC), ObjectId()
    cursor = MagicMock()
    cursor.sort.return_value.limit.return_value.to_list = AsyncMock(
        return_value=[
            {"role": "assistant", "content": "Answer"},
            {"role": "user", "content": "Question"},
        ]
    )
    find = MagicMock(return_value=cursor)
    monkeypatch.setattr(memory, "messages", SimpleNamespace(find=find))
    room = {"_id": ObjectId(), "memory": {"summary": "Summary", "through": at}}
    if has_id:
        room["memory"]["through_id"] = boundary
    assert await memory.recall(room) == ("Summary", [("human", "Question"), ("ai", "Answer")])
    cursor.sort.assert_called_once_with([("created_at", -1), ("_id", -1)])
    cursor.sort.return_value.limit.assert_called_once_with(memory.MAX_RECENT_MESSAGES)
    query = find.call_args.args[0]
    if has_id:
        assert query["$or"][1] == {"created_at": at, "_id": {"$gt": boundary}}
    else:
        assert query["created_at"] == {"$gte": at}
