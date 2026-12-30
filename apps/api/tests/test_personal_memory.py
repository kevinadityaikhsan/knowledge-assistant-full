"""Ownership, forgetting and background-memory failure boundaries."""

import asyncio
import threading
import uuid
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bson import ObjectId

from knowledge_assistant.personal_memory import runtime
from knowledge_assistant.personal_memory.models import MemoryBody
from knowledge_assistant.shared.errors import ApiError


class Store:
    def __init__(self) -> None:
        self.records: dict[str, dict] = {}
        self.entered: threading.Event | None = None
        self.release: threading.Event | None = None
        self.fail_delete = False

    def begin(self) -> SimpleNamespace:
        return SimpleNamespace(
            totals=lambda: {"input_tokens": 50, "output_tokens": 10, "cost_usd": 0.001}
        )

    def remember(self, text: str, owner: str, source: str, room: str, infer: bool) -> list[dict]:
        if self.entered:
            self.entered.set()
            assert self.release.wait(3)
        identifier = str(uuid.uuid4())
        self.records[identifier] = {
            "id": identifier,
            "memory": text,
            "user_id": owner,
            "metadata": {
                "source_chatroom_id": room,
                "source_message_id": source,
                "source_account": room is None,
            },
        }
        return [{"id": identifier}]

    def search(self, question: str, *, filters: dict, top_k: int, threshold: float) -> dict:
        return self.get_all(filters=filters, top_k=top_k)

    def get_all(self, *, filters: dict, top_k: int) -> dict:
        return {
            "results": [
                record.copy()
                for record in self.records.values()
                if record["user_id"] == filters["user_id"]
            ][:top_k]
        }

    def get(self, identifier: str) -> dict | None:
        return self.records.get(identifier)

    def update(
        self, identifier: str, text: str | None = None, metadata: dict | None = None
    ) -> None:
        if text:
            self.records[identifier]["memory"] = text
        self.records[identifier]["metadata"].update(metadata or {})

    def delete(self, identifier: str) -> None:
        if not self.fail_delete:
            self.records.pop(identifier, None)


@pytest.fixture
def memory() -> Iterator[runtime.MemoryRuntime]:
    instance = runtime.MemoryRuntime()
    instance.engine = Store()
    yield instance
    instance.writer.shutdown(wait=True)
    instance.readers.shutdown(wait=True)


async def test_foreign_id_cannot_be_read_edited_or_deleted(memory: runtime.MemoryRuntime) -> None:
    memory.add("alice", "Concise answers", "source", "room", False)
    identifier = next(iter(memory.engine.records))
    for run, operation, args in (
        (memory.read, memory.owned, ("bob", identifier)),
        (memory.write, memory._edit, ("bob", identifier, "Changed")),
        (memory.write, memory._forget, ("bob", identifier, None)),
    ):
        with pytest.raises(ApiError) as failure:
            await run(operation, *args)
        assert failure.value.code == "NOT_FOUND"
    assert memory.engine.records[identifier]["memory"] == "Concise answers"
    assert await memory.listing("bob") == []


async def test_duplicate_provenance_survives_deleting_one_source(
    memory: runtime.MemoryRuntime,
) -> None:
    memory.add("alice", "Concise answers", "a", "room_a", False)
    memory.add("alice", "Concise answers", "b", "room_b", False)
    assert len(await memory.listing("alice")) == 1
    await memory.write(memory._forget, "alice", None, "room_a")
    remaining = await memory.listing("alice")
    assert len(remaining) == 1
    assert remaining[0]["metadata"]["source_chatroom_ids"] == ["room_b"]
    await memory.write(memory._forget, "alice", None, "room_b")
    assert await memory.listing("alice") == []


async def test_partial_delete_never_reports_success(memory: runtime.MemoryRuntime) -> None:
    memory.add("alice", "Concise answers", "a", "room", False)
    memory.add("bob", "Detailed answers", "b", "other", False)
    memory.engine.fail_delete = True
    with pytest.raises(ApiError) as failure:
        await memory.write(memory._forget, "alice", None, None)
    assert failure.value.code == "MEMORY_UNAVAILABLE"
    assert len(await memory.listing("bob")) == 1


async def test_listing_and_clear_include_records_above_a_lowered_save_limit(
    memory: runtime.MemoryRuntime,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for index in range(135):
        memory.engine.remember(f"Fact {index}", "alice", str(index), "room", False)
    memory.engine.remember("Other user", "bob", "other", "other", False)
    monkeypatch.setattr(runtime.settings, "max_saved_memories", 5)
    assert len(await memory.listing("alice")) == 135
    await memory.write(memory._forget, "alice", None, None)
    assert await memory.listing("alice") == []
    assert len(await memory.listing("bob")) == 1


async def test_account_memory_survives_removing_all_repeated_chat_sources(
    memory: runtime.MemoryRuntime,
) -> None:
    memory.add("alice", "Concise answers", "account", None, False)
    for source in ("room_a", "room_b", "room_c"):
        memory.add("alice", "Concise answers", source, source, False)
    records = await memory.listing("alice")
    assert len(records) == 1
    assert records[0]["metadata"]["source_chatroom_ids"] == ["room_a", "room_b", "room_c"]
    for source in ("room_a", "room_b", "room_c"):
        await memory.write(memory._forget, "alice", None, source)
    assert len(await memory.listing("alice")) == 1


async def test_recall_skips_disabled_memory_and_never_waits_for_a_write(
    memory: runtime.MemoryRuntime,
) -> None:
    user = {"_id": ObjectId(), "memory_enabled": False}
    memory.add(str(user["_id"]), "Concise answers", "source", "room", False)
    assert await memory.recall(user, "Question") == []
    user["memory_enabled"] = True
    async with memory.serial:
        recalled = await asyncio.wait_for(memory.recall(user, "Question"), 1)
    assert [record["memory"] for record in recalled] == ["Concise answers"]


async def test_turning_memory_off_never_waits_for_a_running_job(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = {"_id": ObjectId()}
    _, updates = mock_jobs(monkeypatch, user)
    async with memory.serial:
        await asyncio.wait_for(memory.set_enabled(str(user["_id"]), False), 1)
    assert updates[-1]["$set"] == {"memory_enabled": False}
    assert user["memory_revision"] == 1


async def test_a_discarded_write_restores_the_memories_it_merged_into(
    memory: runtime.MemoryRuntime,
) -> None:
    memory.add("alice", "Concise answers", "a", "room_a", False)
    earlier = next(iter(memory.engine.records.values()))
    earlier["metadata"]["source_chatroom_ids"] = ["room_c"]
    added = memory.add("alice", "Concise answers", "b", "room_b", False)
    assert earlier["metadata"]["source_chatroom_ids"] == ["room_a", "room_b", "room_c"]
    memory._discard(added)
    assert earlier["metadata"]["source_chatroom_ids"] == ["room_c"]
    assert len(memory.engine.records) == 1


async def test_a_discarded_merge_adds_no_source_to_a_memory_that_had_one(
    memory: runtime.MemoryRuntime,
) -> None:
    memory.add("alice", "Concise answers", "a", "room_a", False)
    earlier = next(iter(memory.engine.records.values()))
    added = memory.add("alice", "Concise answers", "b", "room_b", False)
    assert runtime.sources(earlier) == {"room_a", "room_b"}
    memory._discard(added)
    assert runtime.sources(earlier) == {"room_a"}


async def test_stopping_closes_the_engine_once_and_refuses_later_requests(
    memory: runtime.MemoryRuntime,
) -> None:
    closed = []
    memory.engine.close = lambda: closed.append(True)
    await memory.stop()
    assert closed == [True]
    with pytest.raises(ApiError) as refused:
        await memory.read(lambda: None)
    assert refused.value.code == "MEMORY_UNAVAILABLE"


async def test_a_write_queued_while_stopping_is_refused_not_failed(
    memory: runtime.MemoryRuntime,
) -> None:
    memory.engine.close = lambda: None
    async with memory.serial:
        queued = asyncio.create_task(memory.write(lambda: None))
        await asyncio.sleep(0)
        memory.stopping.set()
    with pytest.raises(ApiError) as refused:
        await queued
    assert refused.value.code == "MEMORY_UNAVAILABLE"
    await memory.stop()


def mock_jobs(monkeypatch: pytest.MonkeyPatch, user: dict) -> tuple[dict, list[dict]]:
    updates = []

    async def find(*_: object, **kwargs: object) -> dict:
        return dict(user)

    async def update(query: dict, change: dict) -> SimpleNamespace:
        if "memory_revision" in change.get("$inc", {}):
            user["memory_revision"] = user.get("memory_revision", 0) + 1
        updates.append(change)
        return SimpleNamespace(modified_count=1)

    monkeypatch.setattr(runtime, "users", SimpleNamespace(find_one=find, update_one=update))
    monkeypatch.setattr(runtime, "messages", SimpleNamespace(update_one=update))
    room = {"_id": ObjectId()}
    monkeypatch.setattr(
        runtime,
        "chatrooms",
        SimpleNamespace(update_one=AsyncMock(), find_one=AsyncMock(return_value=room)),
    )
    monkeypatch.setattr(runtime, "check_daily_cap", AsyncMock())
    source = {
        "_id": ObjectId(),
        "user_id": user["_id"],
        "memory_job": {
            "revision": 0,
            "question": "Concise answers",
            "room_id": room["_id"],
        },
    }
    return source, updates


async def test_stale_job_is_skipped_without_inference(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, updates = mock_jobs(monkeypatch, {"_id": ObjectId(), "memory_revision": 1})
    await memory.learn(source)
    assert memory.engine.records == {}
    assert updates[-1]["$set"]["memory_job.status"] == "skipped"


async def test_a_failed_extraction_ends_its_job_as_failed_with_its_usage_charged(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, updates = mock_jobs(monkeypatch, {"_id": ObjectId()})
    monkeypatch.setattr(memory.engine, "remember", Mock(side_effect=RuntimeError("refused")))
    await memory.learn(source)
    ended = updates[-1]
    assert ended["$set"]["memory_job.status"] == "failed"
    assert ended["$inc"]["usage.cost_usd"] == 0.001 and memory.engine.records == {}


async def test_clear_during_extraction_cannot_resurrect_memory_and_records_usage(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    user = {"_id": ObjectId()}
    source, updates = mock_jobs(monkeypatch, user)
    memory.engine.entered = threading.Event()
    memory.engine.release = threading.Event()
    work = asyncio.create_task(memory.learn(source))
    assert await asyncio.to_thread(memory.engine.entered.wait, 2)
    clear = asyncio.create_task(memory.forget(str(user["_id"])))
    for _ in range(20):
        if user.get("memory_revision"):
            break
        await asyncio.sleep(0)
    assert user["memory_revision"] == 1
    memory.engine.release.set()
    await asyncio.gather(work, clear)
    assert await memory.listing(str(user["_id"])) == []
    charges = [
        change["$inc"]["usage.cost_usd"]
        for change in updates
        if "usage.cost_usd" in change.get("$inc", {})
    ]
    assert charges == [0.001]


@pytest.mark.parametrize("fails", [False, True])
async def test_shutdown_waits_for_billed_inference_and_preserves_charge(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch, fails: bool
) -> None:
    source, updates = mock_jobs(monkeypatch, {"_id": ObjectId()})
    memory.engine.entered = threading.Event()
    memory.engine.release = threading.Event()
    remember = memory.engine.remember

    def extract(*args: object) -> list[dict]:
        result = remember(*args)
        if fails:
            raise RuntimeError("Storage unavailable after inference")
        return result

    monkeypatch.setattr(memory.engine, "remember", extract)
    work = asyncio.create_task(memory.learn(source))
    assert await asyncio.to_thread(memory.engine.entered.wait, 2)
    work.cancel()
    memory.engine.release.set()
    with pytest.raises(asyncio.CancelledError):
        await work
    assert any(change.get("$inc", {}).get("usage.cost_usd") == 0.001 for change in updates)


def test_empty_saved_memory_is_rejected() -> None:
    with pytest.raises(ValueError):
        MemoryBody(text="  ")


@pytest.mark.parametrize("change", ["deactivated", "chat_deleted"])
async def test_learning_stops_for_a_deactivated_account_or_a_deleted_chat(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch, change: str
) -> None:
    user = {"_id": ObjectId(), "is_active": True}
    source, updates = mock_jobs(monkeypatch, user)
    memory.engine.entered = threading.Event()
    memory.engine.release = threading.Event()
    work = asyncio.create_task(memory.learn(source))
    assert await asyncio.to_thread(memory.engine.entered.wait, 2)
    if change == "deactivated":
        user["is_active"] = False

        async def active(query: dict, *_: object, **__: object) -> dict | None:
            return dict(user) if user["is_active"] else None

        monkeypatch.setattr(runtime.users, "find_one", active)
    else:
        monkeypatch.setattr(runtime.chatrooms, "find_one", AsyncMock(return_value=None))
    memory.engine.release.set()
    await work
    assert memory.engine.records == {}
    assert any(c.get("$inc", {}).get("usage.cost_usd") == 0.001 for c in updates)


async def test_stopping_lets_the_running_job_finish(
    memory: runtime.MemoryRuntime, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, updates = mock_jobs(monkeypatch, {"_id": ObjectId()})
    served = [source]

    async def next_job(*_: object, **__: object) -> dict | None:
        return served.pop() if served else None

    monkeypatch.setattr(runtime.messages, "find_one", next_job, raising=False)
    memory.engine.entered = threading.Event()
    memory.engine.release = threading.Event()
    memory.worker = asyncio.create_task(memory.drain())
    assert await asyncio.to_thread(memory.engine.entered.wait, 2)
    memory.stopping.set()
    memory.engine.release.set()
    await asyncio.wait_for(memory.worker, 2)
    assert updates[-1]["$set"]["memory_job.status"] == "done"
