"""Owned saved memories, serialized mutations and recoverable automatic learning.

Reads run on their own threads and never wait for a write. One writer thread serializes the SDK's
vector-store and SQLite writes, and `serial` admits one mutation at a time.
"""

import asyncio
import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import timedelta
from functools import partial
from typing import Any

from bson import ObjectId
from starlette.exceptions import HTTPException

from knowledge_assistant.clients.mongo import chatrooms, messages, users
from knowledge_assistant.personal_memory.engine import MemoryEngine
from knowledge_assistant.personal_memory.service import enabled
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import jakarta_next_midnight, now
from knowledge_assistant.usage.totals import check_daily_cap

logger = logging.getLogger(__name__)

RECALL_SECONDS = 2


def revision(user: dict) -> int:
    return user.get("memory_revision", 0)


def unavailable() -> ApiError:
    return ApiError(503, "MEMORY_UNAVAILABLE", "Saved memory is temporarily unavailable.")


def sources(record: dict) -> set[str]:
    """The chats a saved memory came from."""
    metadata = record.get("metadata") or {}
    found = set(metadata.get("source_chatroom_ids") or [])
    if metadata.get("source_chatroom_id"):
        found.add(metadata["source_chatroom_id"])
    return found


@dataclass
class Added:
    """What one write added, and the earlier memories it merged duplicates into."""

    records: list[dict] = field(default_factory=list)
    # The metadata each merged memory had before the write.
    merged: dict[str, dict] = field(default_factory=dict)


class MemoryRuntime:
    def __init__(self) -> None:
        self.engine: MemoryEngine | None = None
        self.writer = ThreadPoolExecutor(max_workers=1, thread_name_prefix="memory-writer")
        self.readers = ThreadPoolExecutor(max_workers=2, thread_name_prefix="memory-reader")
        self.serial = asyncio.Lock()
        self.stopping = asyncio.Event()
        self.worker: asyncio.Task | None = None

    async def start(self) -> None:
        logging.getLogger("mem0").setLevel(logging.WARNING)
        self.engine = await asyncio.get_running_loop().run_in_executor(self.writer, MemoryEngine)
        await messages.update_many(
            {"memory_job.status": "running"}, {"$set": {"memory_job.status": "pending"}}
        )
        self.worker = asyncio.create_task(self.drain())

    async def stop(self) -> None:
        """Lets the learning job and the writes in progress finish, then closes the engine once
        the reads in progress are done; requests from then on find saved memory unavailable."""
        self.stopping.set()
        if self.worker:
            await self.worker
        async with self.serial:
            await asyncio.to_thread(self.readers.shutdown, wait=True)
            engine, self.engine = self.engine, None
            if engine:
                await self._written(engine.close)
        self.writer.shutdown(wait=True)

    def admit(self) -> None:
        """Refuses new work while the engine is starting or once the runtime is stopping."""
        if not self.engine or self.stopping.is_set():
            raise unavailable()

    async def read(self, operation: Callable, *args: Any, **kwargs: Any) -> Any:
        self.admit()
        future = asyncio.get_running_loop().run_in_executor(
            self.readers, partial(operation, *args, **kwargs)
        )
        try:
            return await future
        except (ApiError, HTTPException):
            raise
        except Exception as error:
            logger.warning("Saved-memory read failed", exc_info=True)
            raise unavailable() from error

    async def write(self, operation: Callable, *args: Any, **kwargs: Any) -> Any:
        self.admit()
        async with self.serial:
            # A write that waited for `serial` while the runtime stopped is refused too.
            self.admit()
            return await self._written(operation, *args, **kwargs)

    async def _written(self, operation: Callable, *args: Any, **kwargs: Any) -> Any:
        """Runs a mutation on the writer thread; the caller holds `serial`. A started mutation
        completes before a cancellation spreads."""
        future = asyncio.get_running_loop().run_in_executor(
            self.writer, partial(operation, *args, **kwargs)
        )
        try:
            return await asyncio.shield(future)
        except asyncio.CancelledError:
            with suppress(Exception):
                await asyncio.shield(future)
            raise
        except (ApiError, HTTPException):
            raise
        except Exception as error:
            logger.warning("Saved-memory write failed", exc_info=True)
            raise unavailable() from error

    def records(self, user_id: str) -> list[dict]:
        limit = max(100, settings.max_saved_memories + 10)
        while True:
            records = self.engine.get_all(filters={"user_id": user_id}, top_k=limit)["results"]
            if len(records) < limit:
                return records
            limit *= 2

    async def listing(self, user_id: str) -> list[dict]:
        return await self.read(self.records, user_id)

    def owned(self, user_id: str, memory_id: str) -> dict:
        try:
            uuid.UUID(memory_id)
        except ValueError:
            raise not_found() from None
        record = self.engine.get(memory_id)
        if not record or record.get("user_id") != user_id:
            raise not_found()
        return record

    async def recall(self, user: dict, question: str) -> list[dict]:
        if not enabled(user) or not self.engine:
            return []
        try:
            async with asyncio.timeout(RECALL_SECONDS):
                return await self.read(self.search, str(user["_id"]), question)
        except Exception:
            logger.warning("Saved-memory recall unavailable", exc_info=True)
            return []

    def search(self, user_id: str, question: str) -> list[dict]:
        return self.engine.search(question, filters={"user_id": user_id}, top_k=5, threshold=0.15)[
            "results"
        ]

    def add(self, user_id: str, text: str, source: str, room_id: str | None, infer: bool) -> Added:
        before = self.records(user_id)
        if len(before) >= settings.max_saved_memories:
            raise ApiError(409, "MEMORY_LIMIT_REACHED", "Remove a saved memory to make room.")
        added = Added(self.engine.remember(text, user_id, source, room_id, infer))
        added.merged = self._deduplicate(user_id, before)
        records = self.records(user_id)
        old_ids = {record["id"] for record in before}
        new_records = [record for record in records if record["id"] not in old_ids]
        for excess in new_records[max(0, settings.max_saved_memories - len(before)) :]:
            self.engine.delete(excess["id"])
        return added

    def _deduplicate(self, user_id: str, before: list[dict]) -> dict[str, dict]:
        """Merges memories with the same text into the earlier one, keeping every source; returns
        the metadata each merged memory had before."""
        known = {record["memory"].strip().casefold(): record for record in before}
        merged: dict[str, dict] = {}
        for record in self.records(user_id):
            key = record["memory"].strip().casefold()
            previous = known.get(key)
            if previous and previous["id"] != record["id"]:
                metadata = dict(previous.get("metadata") or {})
                # mem0 merges metadata on update, so the restore names each key this write sets.
                before = {"source_chatroom_ids": None, "source_account": None, **metadata}
                merged.setdefault(previous["id"], before)
                metadata["source_chatroom_ids"] = sorted(sources(previous) | sources(record))
                metadata["source_account"] = metadata.get("source_account", False) or (
                    record.get("metadata") or {}
                ).get("source_account", False)
                self.engine.update(previous["id"], metadata=metadata)
                previous["metadata"] = metadata
                self.engine.delete(record["id"])
            else:
                known[key] = record
        return merged

    def _discard(self, added: Added) -> None:
        """Undoes a write: removes what it added and restores the memories it merged into."""
        for record in added.records:
            if self.engine.get(record["id"]):
                self.engine.delete(record["id"])
        for memory_id, metadata in added.merged.items():
            if self.engine.get(memory_id):
                self.engine.update(memory_id, metadata=metadata)

    async def save(self, user: dict, text: str, room_id: str | None = None) -> None:
        self.admit()
        async with self.serial:
            self.admit()
            # The account is read again once the write is admitted, so a change made while it
            # waited applies.
            fresh = await users.find_one({"_id": user["_id"], "is_active": True})
            if fresh is None:
                raise not_found()
            if not enabled(fresh):
                raise ApiError(
                    409, "MEMORY_DISABLED", "Enable personal memory on the Saved memories page."
                )
            await self._written(self.add, str(user["_id"]), text, uuid.uuid4().hex, room_id, False)

    async def edit(self, user_id: str, memory_id: str, text: str) -> None:
        await self.invalidate(user_id)
        await self.write(self._edit, user_id, memory_id, text)

    def _edit(self, user_id: str, memory_id: str, text: str) -> None:
        self.owned(user_id, memory_id)
        self.engine.update(memory_id, text=text)

    async def invalidate(self, user_id: str) -> None:
        """Marks learning jobs started before this change as stale."""
        await users.update_one({"_id": ObjectId(user_id)}, {"$inc": {"memory_revision": 1}})

    async def forget(
        self, user_id: str, memory_id: str | None = None, room_id: str | None = None
    ) -> None:
        await self.invalidate(user_id)
        await self.write(self._forget, user_id, memory_id, room_id)

    def _forget(self, user_id: str, memory_id: str | None, room_id: str | None) -> None:
        """Forgets one memory, those from one chat, or all of an account's; a memory also saved
        from elsewhere keeps its other sources."""
        records = (
            [self.owned(user_id, memory_id)] if memory_id is not None else self.records(user_id)
        )
        removed = []
        for record in records:
            found = sources(record)
            if room_id is not None and room_id not in found:
                continue
            metadata = record.get("metadata") or {}
            if room_id is not None and (found - {room_id} or metadata.get("source_account")):
                self.engine.update(
                    record["id"],
                    metadata={
                        "source_chatroom_ids": sorted(found - {room_id}),
                        "source_chatroom_id": None,
                    },
                )
            else:
                self.engine.delete(record["id"])
                removed.append(record["id"])
        if any(self.engine.get(identifier) for identifier in removed):
            raise ApiError(503, "MEMORY_UNAVAILABLE", "Some saved memories could not be removed.")

    async def set_enabled(self, user_id: str, value: bool) -> None:
        """Applies at once: a learning job in progress sees the new revision and discards what it
        learned."""
        await users.update_one(
            {"_id": ObjectId(user_id)},
            {"$set": {"memory_enabled": value}, "$inc": {"memory_revision": 1}},
        )

    async def drain(self) -> None:
        while not self.stopping.is_set():
            try:
                source = await messages.find_one(
                    {
                        "memory_job.status": "pending",
                        "$or": [
                            {"memory_job.next_attempt_at": {"$exists": False}},
                            {"memory_job.next_attempt_at": {"$lte": now()}},
                        ],
                    },
                    sort=[("created_at", 1)],
                )
                if source:
                    await self.learn(source)
                else:
                    await self._rest(2)
            except Exception:
                logger.exception("Saved-memory background work failed")
                await self._rest(5)

    async def _rest(self, seconds: float) -> None:
        with suppress(TimeoutError):
            await asyncio.wait_for(self.stopping.wait(), seconds)

    async def _learnable(self, user_id: ObjectId, job: dict) -> dict | None:
        """The account while it may learn from the job: active, memory on, unchanged since the
        job was scheduled, and with the source chat not deleted."""
        user = await users.find_one({"_id": user_id, "is_active": True})
        if not user or not enabled(user) or revision(user) != job["revision"]:
            return None
        live = await chatrooms.find_one({"_id": job["room_id"], "deleted_at": None}, {"_id": 1})
        return user if live else None

    async def _mark(self, source: dict, status: str) -> None:
        await messages.update_one({"_id": source["_id"]}, {"$set": {"memory_job.status": status}})

    async def learn(self, source: dict) -> None:
        job = source["memory_job"]
        if job["attempts"] >= 2:
            await self._mark(source, "failed")
            return
        user = await self._learnable(source["user_id"], job)
        if user is None:
            await self._mark(source, "skipped")
            return
        try:
            await check_daily_cap(user)
        except ApiError:
            await messages.update_one(
                {"_id": source["_id"]},
                {"$set": {"memory_job.next_attempt_at": jakarta_next_midnight()}},
            )
            return
        await messages.update_one(
            {"_id": source["_id"]},
            {"$set": {"memory_job.status": "running"}, "$inc": {"memory_job.attempts": 1}},
        )
        tracker, error = None, None
        try:
            async with self.serial:
                if await self._learnable(source["user_id"], job) is None:
                    await self._mark(source, "skipped")
                    return
                tracker = self.engine.begin()
                added = await self._written(
                    self.add,
                    str(user["_id"]),
                    job["question"],
                    str(source["_id"]),
                    str(job["room_id"]),
                    True,
                )
                if await self._learnable(source["user_id"], job) is None:
                    await self._written(self._discard, added)
        except asyncio.CancelledError as cancelled:
            # Inference that ran is charged, and the job stays retryable.
            if tracker is not None:
                await asyncio.shield(self._record(source, job, tracker.totals(), cancelled))
            raise
        except Exception as failure:
            error = failure
            logger.warning("Automatic saved-memory write failed", exc_info=True)
        await self._record(source, job, tracker.totals() if tracker else {}, error)

    async def _record(
        self, source: dict, job: dict, usage: dict, error: BaseException | None
    ) -> None:
        """Saves the job's outcome and charges its model usage to the answer and its chat."""
        status = ("pending" if job["attempts"] < 1 else "failed") if error else "done"
        updated = await messages.update_one(
            {"_id": source["_id"], "memory_job.status": "running"},
            {
                "$inc": {f"usage.{key}": value for key, value in usage.items()},
                "$set": {
                    "memory_job.status": status,
                    "memory_job.finished_at": now(),
                    "memory_job.next_attempt_at": now() + timedelta(seconds=30),
                },
            },
        )
        if updated.modified_count and usage:
            await chatrooms.update_one(
                {"_id": job["room_id"]},
                {"$inc": {f"usage.{key}": value for key, value in usage.items()}},
            )


memory_runtime = MemoryRuntime()
