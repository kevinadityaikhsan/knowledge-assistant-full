import asyncio
import contextvars
from collections.abc import AsyncIterator
from contextlib import aclosing
from types import SimpleNamespace
from unittest.mock import AsyncMock

import anyio
import pytest
from bson import ObjectId
from starlette.requests import ClientDisconnect

from knowledge_assistant.chat import lock, sse, stream
from knowledge_assistant.chat import router as chat_router
from knowledge_assistant.chatrooms import service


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


async def test_blank_initial_title_uses_the_automatic_title(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms = Rooms(user["_id"], 0)
    rooms.resume.set()
    monkeypatch.setattr(service, "chatrooms", rooms)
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
            yield {"event": "token", "data": {"text": self.parts[0]}}
            self.generating.set()
            await asyncio.Event().wait()
        finally:
            self.stopped.set()

    async def save(self, _: str | None) -> str:
        self.saved.append((self.status, "".join(self.parts)))
        if self.save_fails:
            raise ValueError("save failed")
        return str(ObjectId())

    def figure_events(self) -> list[dict]:
        return []


async def test_concurrent_creations_have_no_chat_count_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user = {"_id": ObjectId()}
    rooms = Rooms(user["_id"], 5)
    rooms.resume.set()
    monkeypatch.setattr(service, "chatrooms", rooms)
    created = await asyncio.gather(
        *(service.create_chatroom(user, None, ["finance"]) for _ in range(8))
    )
    assert len(rooms.items) == 13
    assert len({room["_id"] for room in created}) == 8
    await service.delete_chatroom(created[0])
    await service.delete_chatroom(created[0])
    assert await rooms.count_documents({"user_id": user["_id"]}) == 12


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

    monkeypatch.setattr(lock.asyncio, "sleep", sleep)
    monkeypatch.setattr(lock, "redis", SimpleNamespace(eval=evaluate))
    with pytest.raises((RuntimeError, ConnectionError)):
        await lock.keep_answer_lock(ObjectId(), "owner")


@pytest.mark.parametrize("renewal", [RuntimeError("lost ownership"), ConnectionError("Redis down")])
@pytest.mark.parametrize("save_fails", [False, True])
async def test_lease_failure_stops_generation_ends_the_stream_and_releases_lock(
    monkeypatch: pytest.MonkeyPatch, renewal: Exception, save_fails: bool
) -> None:
    active_streams = stream.CHAT_STREAMS._value.get()
    title_stopped = asyncio.Event()
    released = []
    room = {"_id": ObjectId(), "title": "New chat", "space_ids": ["finance"]}
    run = StreamRun(save_fails)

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
    monkeypatch.setattr(stream, "messages", SimpleNamespace(insert_one=insert))
    monkeypatch.setattr(stream.guard, "repeat_problem", repeat)
    monkeypatch.setattr(stream, "retitle", title)
    monkeypatch.setattr(stream, "keep_answer_lock", keep)
    monkeypatch.setattr(stream, "release_answer_lock", release)
    monkeypatch.setattr(stream, "_in_background", lambda work: work.close())
    events = []

    async def collect() -> None:
        async for event in sse.with_heartbeat(
            stream.answer_events(room, {"_id": ObjectId()}, "Question", "owner")
        ):
            events.append(event)

    await collect()
    assert '"status": "failed"' in events[-1]
    assert any("could not be saved" in event for event in events) == save_fails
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
    monkeypatch.setattr(sse, "HEARTBEAT_SECONDS", 0.001)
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

    async with aclosing(sse.with_heartbeat(events())) as heartbeat:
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


@pytest.mark.parametrize("live", [True, False])
async def test_a_chat_deleted_while_answering_teaches_no_saved_memory(
    monkeypatch: pytest.MonkeyPatch, live: bool
) -> None:
    room, user = {"_id": ObjectId()}, {"_id": ObjectId()}
    run = stream.AnswerRun(room, user, "I prefer short answers", None)
    run.status, run.learn_memory, run.memory_only = "completed", True, True
    schedule, record = AsyncMock(), AsyncMock()
    monkeypatch.setattr(stream.personal_memory, "schedule", schedule)
    monkeypatch.setattr(stream.guard, "record_answer", record)
    monkeypatch.setattr(
        stream,
        "chatrooms",
        SimpleNamespace(find_one=AsyncMock(return_value=room if live else None)),
    )
    await stream._after_answer(run, room, user, str(ObjectId()), "auto:text")
    assert schedule.await_count == int(live)
    record.assert_awaited_once()


@pytest.mark.parametrize("starts", [False, True])
async def test_an_answer_stream_that_never_starts_frees_its_lock(
    monkeypatch: pytest.MonkeyPatch, starts: bool
) -> None:
    released: list[tuple] = []

    async def release(*args: object) -> None:
        released.append(args)

    monkeypatch.setattr(chat_router, "release_answer_lock", release)

    async def events() -> AsyncIterator[str]:
        yield "event: done\ndata: {}\n\n"

    room = ObjectId()
    response = chat_router.AnswerResponse(events(), room, "owner")

    async def send(message: dict) -> None:
        if not starts:
            raise OSError("The client left.")

    async def receive() -> dict:
        return {"type": "http.disconnect"}

    scope = {"type": "http", "asgi": {"spec_version": "2.4"}}
    if starts:
        await response(scope, receive, send)
    else:
        with pytest.raises(ClientDisconnect):
            await response(scope, receive, send)
    # A started stream's answer releases the lock itself once it is saved.
    assert released == ([] if starts else [(room, "owner")])


@pytest.mark.parametrize("leaves", ["while waiting", "while sending"])
async def test_a_client_that_leaves_mid_answer_still_saves_it_and_frees_the_chat(
    monkeypatch: pytest.MonkeyPatch, leaves: str
) -> None:
    done: list[str] = []
    left = asyncio.Event()

    async def release(*_: object) -> None:
        done.append("released")

    async def answer() -> AsyncIterator[str]:
        keeper = asyncio.create_task(asyncio.sleep(3600))
        try:
            yield "event: token\ndata: {}\n\n"
            await lock.while_locked(asyncio.sleep(3600), keeper)
        finally:
            # Like answer_data: saving takes several loop turns and is shielded from the client.
            with anyio.CancelScope(shield=True):
                try:
                    for _ in range(5):
                        await asyncio.sleep(0)
                    done.append("saved")
                finally:
                    keeper.cancel()
                    await asyncio.gather(keeper, return_exceptions=True)
                    await release()

    async def send(message: dict) -> None:
        if message.get("body"):
            left.set()
            if leaves == "while sending":
                await asyncio.Event().wait()

    async def receive() -> dict:
        await left.wait()
        return {"type": "http.disconnect"}

    monkeypatch.setattr(chat_router, "release_answer_lock", release)
    response = chat_router.AnswerResponse(answer(), ObjectId(), "owner")
    # Uvicorn reports ASGI 2.3, so Starlette cancels the stream once the client leaves.
    await response({"type": "http", "asgi": {"spec_version": "2.3"}}, receive, send)
    assert done == ["saved", "released"]


async def test_follow_up_work_drains_cancels_what_overruns_and_logs_failures(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    finished, cancelled = [], []

    async def quick() -> None:
        await asyncio.sleep(0)
        # Work started while draining is waited for too.
        stream._in_background(later())

    async def later() -> None:
        finished.append("later")

    async def stuck() -> None:
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append("stuck")

    async def failing() -> None:
        raise ValueError("coverage write failed")

    for work in (quick(), stuck(), failing()):
        stream._in_background(work)
    await stream.drain_background(0.2)
    assert finished == ["later"] and cancelled == ["stuck"]
    assert not stream._background
    assert "Follow-up work after an answer failed" in caplog.text


async def test_coverage_reviews_the_saved_answer_with_its_view_source_once(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    room, user = {"_id": ObjectId()}, {"_id": ObjectId()}
    run = stream.AnswerRun(room, user, "Show the travel limits", None)
    run.status, run.visualization = "completed", {"title": "Limits", "activities": [{"id": "a"}]}
    run.answer = stream.answer_for_review("The limits are shown.", run.visualization)
    checked = []

    async def coverage(*args: object) -> None:
        checked.append(args[-1])

    monkeypatch.setattr(stream, "check_coverage", coverage)
    monkeypatch.setattr(stream.guard, "record_answer", AsyncMock())
    await stream._after_answer(run, room, user, str(ObjectId()), "auto:text")
    await stream.drain_background(1)
    assert checked == [run.answer]
    assert checked[0].count("Interactive answer source:") == 1


class FigureRun(StreamRun):
    """A run whose answer holds a figure, revealed only by its snapshot after the save."""

    def __init__(self) -> None:
        super().__init__(save_fails=False)
        self.revealed_after: list[int] = []

    async def graph_events(self, *_: object):
        yield {"event": "token", "data": {"text": self.parts[0]}}
        yield {"event": "protocol", "data": {"type": "ACTIVITY_SNAPSHOT", "messageId": "fig"}}

    async def check_visual(self) -> None:
        return None

    def citations(self) -> list:
        return []

    def figure_events(self) -> list[dict]:
        self.revealed_after.append(len(self.saved))
        return [{"event": "protocol", "data": {"type": "ACTIVITY_SNAPSHOT", "messageId": "fig"}}]


async def test_a_client_leaving_right_after_the_save_keeps_the_saved_figure(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    active_streams = stream.CHAT_STREAMS._value.get()
    released = []
    run = FigureRun()
    room = {"_id": ObjectId(), "title": "Absence", "space_ids": ["finance"]}

    async def insert(_: dict) -> SimpleNamespace:
        return SimpleNamespace(inserted_id=ObjectId())

    async def keep(*_: object) -> None:
        await asyncio.Event().wait()

    async def release(*args: object) -> None:
        released.append(args)

    monkeypatch.setattr(stream, "AnswerRun", lambda *_: run)
    monkeypatch.setattr(stream, "messages", SimpleNamespace(insert_one=insert))
    monkeypatch.setattr(stream.guard, "repeat_problem", AsyncMock(return_value=None))
    monkeypatch.setattr(stream, "retitle", AsyncMock(return_value=None))
    monkeypatch.setattr(stream, "keep_answer_lock", keep)
    monkeypatch.setattr(stream, "release_answer_lock", release)
    monkeypatch.setattr(stream, "_after_answer", AsyncMock())
    source = stream.answer_data(room, {"_id": ObjectId()}, "Compare absence", "owner")
    snapshots = 0
    async for event in source:
        snapshots += event["data"].get("type") == "ACTIVITY_SNAPSHOT"
        if snapshots == 2:
            break
    await source.aclose()
    assert run.saved == [("completed", "partial answer")] and run.revealed_after == [1]
    assert released == [(room["_id"], "owner")]
    assert stream.CHAT_STREAMS._value.get() == active_streams
