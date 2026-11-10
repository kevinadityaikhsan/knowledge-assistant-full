import asyncio
import contextvars
from collections.abc import AsyncIterator
from contextlib import aclosing
from types import SimpleNamespace

import pytest
from bson import ObjectId

from knowledge_assistant.chat import stream
from knowledge_assistant.chatrooms import service
from knowledge_assistant.shared.errors import ApiError


class Rooms:
    def __init__(self, owner: ObjectId, count: int) -> None:
        self.items = [
            {"_id": ObjectId(), "user_id": owner, "deleted_at": None} for _ in range(count)
        ]
        self.entered = asyncio.Event()
        self.resume = asyncio.Event()

    async def count_documents(self, query: dict) -> int:
        return sum(
            room["user_id"] == query["user_id"] and room["deleted_at"] is None
            for room in self.items
        )

    async def insert_one(self, room: dict) -> SimpleNamespace:
        self.entered.set()
        await self.resume.wait()
        room = {**room, "_id": ObjectId()}
        self.items.append(room)
        return SimpleNamespace(inserted_id=room["_id"])

    async def update_one(self, query: dict, update: dict) -> None:
        for room in self.items:
            if room["_id"] == query["_id"] and room["deleted_at"] is None:
                room.update(update["$set"])


class Users:
    count = 0

    async def update_one(self, _: dict, update: dict) -> None:
        self.count = update["$set"]["chatroom_count"]


async def test_blank_initial_title_uses_the_automatic_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms = Rooms(user["_id"], 0)
    rooms.resume.set()
    monkeypatch.setattr(service, "chatrooms", rooms)
    monkeypatch.setattr(service, "users", Users())
    room = await service.create_chatroom(user, "  ", ["finance"])
    assert room["title"] == service.DEFAULT_TITLE
    assert room["title_source"] == "auto"


class StreamRun:
    def __init__(self, save_fails: bool) -> None:
        self.status = "completed"
        self.parts = ["partial answer"]
        self.sources = []
        self.tracker = object()
        self.generating, self.stopped = asyncio.Event(), asyncio.Event()
        self.save_fails = save_fails
        self.saved = []

    async def graph_events(self, *_: object):
        try:
            yield stream.sse("token", {"text": self.parts[0]})
            self.generating.set()
            await asyncio.Event().wait()
        finally:
            self.stopped.set()

    async def save(self, _: str | None) -> str:
        self.saved.append((self.status, "".join(self.parts)))
        if self.save_fails:
            raise ValueError("save failed")
        return str(ObjectId())


async def test_concurrent_creations_do_not_erase_an_inflight_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms, users = Rooms(user["_id"], 4), Users()
    monkeypatch.setattr(service, "chatrooms", rooms)
    monkeypatch.setattr(service, "users", users)
    first = asyncio.create_task(service.create_chatroom(user, None, ["finance"]))
    await rooms.entered.wait()
    second = asyncio.create_task(service.create_chatroom(user, None, ["finance"]))
    await asyncio.sleep(0)
    assert not second.done()
    rooms.resume.set()
    await first
    with pytest.raises(ApiError) as error:
        await second
    assert error.value.code == "CHATROOM_QUOTA_EXCEEDED"
    assert len(rooms.items) == users.count == 5


async def test_deleting_twice_frees_one_slot_and_recounts_before_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms, users = Rooms(user["_id"], 5), Users()
    monkeypatch.setattr(service, "chatrooms", rooms)
    monkeypatch.setattr(service, "users", users)
    await asyncio.gather(
        service.delete_chatroom(rooms.items[0]), service.delete_chatroom(rooms.items[0])
    )
    assert users.count == 4
    rooms.resume.set()
    await service.create_chatroom(user, None, ["finance"])
    assert users.count == 5
    assert await rooms.count_documents({"user_id": user["_id"]}) == 5


async def test_cancelled_insert_repairs_counter_from_actual_room_state(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms, users = Rooms(user["_id"], 4), Users()
    users.count = 2

    async def cancelled_insert(room: dict) -> None:
        rooms.items.append({**room, "_id": ObjectId()})
        raise asyncio.CancelledError

    monkeypatch.setattr(rooms, "insert_one", cancelled_insert)
    monkeypatch.setattr(service, "chatrooms", rooms)
    monkeypatch.setattr(service, "users", users)
    with pytest.raises(asyncio.CancelledError):
        await service.create_chatroom(user, None, ["finance"])
    assert users.count == 5
    with pytest.raises(ApiError):
        await service.create_chatroom(user, None, ["finance"])


@pytest.mark.parametrize("renewal", [0, ConnectionError("Redis unavailable")])
async def test_renewal_reports_lost_ownership_or_connection_failure(
    monkeypatch: pytest.MonkeyPatch, renewal: int | Exception
) -> None:
    async def sleep(_: float) -> None:
        return None

    async def evaluate(*_: object) -> int:
        if isinstance(renewal, Exception):
            raise renewal
        return renewal

    monkeypatch.setattr(service.asyncio, "sleep", sleep)
    monkeypatch.setattr(service, "redis", SimpleNamespace(eval=evaluate))
    with pytest.raises((RuntimeError, ConnectionError)):
        await service.keep_answer_lock(ObjectId(), "owner")


@pytest.mark.parametrize("renewal", [RuntimeError("lost ownership"), ConnectionError("Redis down")])
@pytest.mark.parametrize("save_fails", [False, True])
async def test_lease_failure_stops_generation_saves_failure_and_releases_lock(
    monkeypatch: pytest.MonkeyPatch, renewal: Exception, save_fails: bool
) -> None:
    active_streams = stream.CHAT_STREAMS._value.get()
    title_stopped = asyncio.Event()
    released = []
    room = {"_id": ObjectId(), "title": "New chat"}
    run = StreamRun(save_fails)

    async def recall(_: dict) -> tuple[str, list]:
        return "", []

    async def insert(_: dict) -> SimpleNamespace:
        return SimpleNamespace(inserted_id=ObjectId())

    async def repeat(*_: object) -> None:
        return None

    async def title(*_: object) -> None:
        try:
            await asyncio.Event().wait()
        finally:
            title_stopped.set()

    async def keep(*_: object) -> None:
        await run.generating.wait()
        raise renewal

    async def release(*args: object) -> None:
        released.append(args)

    monkeypatch.setattr(stream, "AnswerRun", lambda *_: run)
    monkeypatch.setattr(stream, "recall", recall)
    monkeypatch.setattr(stream, "messages", SimpleNamespace(insert_one=insert))
    monkeypatch.setattr(stream.guard, "repeat_problem", repeat)
    monkeypatch.setattr(stream, "retitle", title)
    monkeypatch.setattr(stream, "keep_answer_lock", keep)
    monkeypatch.setattr(stream, "release_answer_lock", release)
    monkeypatch.setattr(stream, "_in_background", lambda work: work.close())
    events = []

    async def collect() -> None:
        async for event in stream.with_heartbeat(
            stream.answer_events(room, {"_id": ObjectId()}, "Question", "owner")
        ):
            events.append(event)

    if save_fails:
        with pytest.raises(ValueError, match="save failed"):
            await collect()
    else:
        await collect()
        assert '"status": "failed"' in events[-1]
    assert run.stopped.is_set() and title_stopped.is_set()
    assert run.saved == [("failed", "partial answer")]
    assert released == [(room["_id"], "owner")]
    assert stream.CHAT_STREAMS._value.get() == active_streams
    assert any("event: error" in event for event in events)


async def test_each_answer_step_sees_what_an_earlier_step_entered() -> None:
    marker = contextvars.ContextVar("marker", default="unset")

    async def events():
        marker.set("entered")
        yield "first"
        yield marker.get()

    keeper = asyncio.create_task(asyncio.sleep(3600))
    try:
        seen = [event async for event in stream._locked_events(events(), keeper)]
    finally:
        keeper.cancel()
    assert seen == ["first", "entered"]


@pytest.mark.parametrize("ending", ["completed", "failed", "disconnected", "cancelled"])
async def test_idle_stream_sends_comments_without_restarting_or_leaking_work(
    monkeypatch: pytest.MonkeyPatch, ending: str
) -> None:
    monkeypatch.setattr(stream, "HEARTBEAT_SECONDS", 0.001)
    resume, closed = asyncio.Event(), asyncio.Event()
    marker = contextvars.ContextVar("heartbeat_marker", default="unset")
    calls = []

    async def events() -> AsyncIterator[str]:
        try:
            marker.set("entered")
            yield "first"
            calls.append("waiting")
            await resume.wait()
            if ending == "failed":
                raise ValueError("upstream failed")
            yield marker.get()
        finally:
            closed.set()

    async with aclosing(stream.with_heartbeat(events())) as heartbeat:
        assert await anext(heartbeat) == "first"
        assert await anext(heartbeat) == ": keepalive\n\n"
        assert await anext(heartbeat) == ": keepalive\n\n"
        assert calls == ["waiting"] and not closed.is_set()
        if ending == "disconnected":
            await heartbeat.aclose()
        elif ending == "cancelled":
            waiting = asyncio.create_task(anext(heartbeat))
            await asyncio.sleep(0)
            waiting.cancel()
            with pytest.raises(asyncio.CancelledError):
                await waiting
        else:
            resume.set()
            if ending == "failed":
                with pytest.raises(ValueError, match="upstream failed"):
                    await anext(heartbeat)
            else:
                assert await anext(heartbeat) == "entered"
                with pytest.raises(StopAsyncIteration):
                    await anext(heartbeat)
    assert closed.is_set()
