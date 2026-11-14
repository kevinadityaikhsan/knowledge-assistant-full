"""Owned saved memories, serialized mutations and recoverable automatic learning."""

import asyncio
import logging
import uuid
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from typing import Any

from bson import ObjectId

from knowledge_assistant.clients.mongo import chatrooms, messages, users
from knowledge_assistant.personal_memory.engine import MemoryEngine
from knowledge_assistant.personal_memory.service import enabled
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import jakarta_next_midnight, now
from knowledge_assistant.usage.totals import check_daily_cap

logger = logging.getLogger(__name__)


def revision(user: dict) -> int:
    return user.get("memory_revision", 0)


class PersonalMemory:
    def __init__(self) -> None:
        self.engine: MemoryEngine | None = None
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="personal-memory")
        self.serial = asyncio.Lock()
        self.pending: set[asyncio.Task] = set()
        self.worker: asyncio.Task | None = None

    async def start(self) -> None:
        logging.getLogger("mem0").setLevel(logging.WARNING)
        self.engine = await asyncio.get_running_loop().run_in_executor(self.executor, MemoryEngine)
        await messages.update_many(
            {"memory_job.status": "running"}, {"$set": {"memory_job.status": "pending"}}
        )
        self.worker = asyncio.create_task(self.drain())

    async def stop(self) -> None:
        if self.worker:
            self.worker.cancel()
            await asyncio.gather(self.worker, return_exceptions=True)
        await asyncio.gather(*self.pending, return_exceptions=True)
        if self.engine:
            await self.call(self.engine.close)
        self.executor.shutdown(wait=True)

    async def call(self, operation: Callable, *args: Any, **kwargs: Any) -> Any:
        if not self.engine:
            raise ApiError(503, "MEMORY_UNAVAILABLE", "Saved memory is temporarily unavailable.")
        async with self.serial:
            future = asyncio.get_running_loop().run_in_executor(
                self.executor, lambda: operation(*args, **kwargs)
            )
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                await asyncio.shield(future)
                raise
            except ApiError:
                raise
            except Exception as error:
                logger.warning("Saved-memory operation failed", exc_info=True)
                raise ApiError(
                    503, "MEMORY_UNAVAILABLE", "Saved memory is temporarily unavailable."
                ) from error

    def records(self, user_id: str) -> list[dict]:
        limit = max(100, settings.max_saved_memories + 10)
        while True:
            records = self.engine.get_all(filters={"user_id": user_id}, top_k=limit)["results"]
            if len(records) < limit:
                return records
            limit *= 2

    async def listing(self, user_id: str) -> list[dict]:
        return await self.call(self.records, user_id)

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
        if not enabled(user) or not self.engine or self.serial.locked():
            return []
        task = asyncio.create_task(self.call(self.search, str(user["_id"]), question))
        self.pending.add(task)
        task.add_done_callback(self._finished)
        try:
            return await asyncio.wait_for(asyncio.shield(task), timeout=2)
        except Exception:
            logger.warning("Saved-memory recall unavailable", exc_info=True)
            return []

    def _finished(self, task: asyncio.Task) -> None:
        self.pending.discard(task)
        if not task.cancelled():
            task.exception()

    def search(self, user_id: str, question: str) -> list[dict]:
        return self.engine.search(question, filters={"user_id": user_id}, top_k=5, threshold=0.15)[
            "results"
        ]

    def add(self, user_id: str, text: str, source: str, room_id: str | None, infer: bool) -> list:
        before = self.records(user_id)
        if len(before) >= settings.max_saved_memories:
            raise ApiError(409, "MEMORY_LIMIT_REACHED", "Remove a saved memory to make room.")
        added = self.engine.remember(text, user_id, source, room_id, infer)
        self._deduplicate(user_id, before)
        records = self.records(user_id)
        old_ids = {record["id"] for record in before}
        new_records = [record for record in records if record["id"] not in old_ids]
        for excess in new_records[max(0, settings.max_saved_memories - len(before)) :]:
            self.engine.delete(excess["id"])
        return added

    def _deduplicate(self, user_id: str, before: list[dict]) -> None:
        known = {record["memory"].strip().casefold(): record for record in before}
        for record in self.records(user_id):
            key = record["memory"].strip().casefold()
            previous = known.get(key)
            if previous and previous["id"] != record["id"]:
                metadata = dict(previous.get("metadata") or {})
                sources = set(metadata.get("source_chatroom_ids") or [])
                for entry in (previous, record):
                    source = (entry.get("metadata") or {}).get("source_chatroom_id")
                    if source:
                        sources.add(source)
                metadata["source_chatroom_ids"] = sorted(sources)
                metadata["source_account"] = metadata.get("source_account", False) or (
                    record.get("metadata") or {}
                ).get("source_account", False)
                self.engine.update(previous["id"], metadata=metadata)
                previous["metadata"] = metadata
                self.engine.delete(record["id"])
            else:
                known[key] = record

    async def save(self, user: dict, text: str, room_id: str | None = None) -> None:
        if not enabled(user):
            raise ApiError(
                409, "MEMORY_DISABLED", "Enable personal memory on the Saved memories page."
            )
        await self.call(self.add, str(user["_id"]), text, uuid.uuid4().hex, room_id, False)

    async def edit(self, user_id: str, memory_id: str, text: str) -> None:
        await self.invalidate(user_id)
        await self.call(self._edit, user_id, memory_id, text)

    def _edit(self, user_id: str, memory_id: str, text: str) -> None:
        self.owned(user_id, memory_id)
        self.engine.update(memory_id, text=text)

    async def invalidate(self, user_id: str) -> None:
        await users.update_one({"_id": ObjectId(user_id)}, {"$inc": {"memory_revision": 1}})

    async def forget(
        self, user_id: str, memory_id: str | None = None, room_id: str | None = None
    ) -> None:
        await self.invalidate(user_id)
        await self.call(self._forget, user_id, memory_id, room_id)

    def _forget(self, user_id: str, memory_id: str | None, room_id: str | None) -> None:
        records = [self.owned(user_id, memory_id)] if memory_id else self.records(user_id)
        removed = []
        for record in records:
            metadata = record.get("metadata") or {}
            sources = set(metadata.get("source_chatroom_ids") or [])
            if metadata.get("source_chatroom_id"):
                sources.add(metadata["source_chatroom_id"])
            if room_id and room_id not in sources:
                continue
            if room_id and (sources - {room_id} or metadata.get("source_account")):
                self.engine.update(
                    record["id"],
                    metadata={
                        "source_chatroom_ids": sorted(sources - {room_id}),
                        "source_chatroom_id": None,
                    },
                )
            else:
                self.engine.delete(record["id"])
                removed.append(record["id"])
        if any(self.engine.get(identifier) for identifier in removed):
            raise ApiError(503, "MEMORY_UNAVAILABLE", "Some saved memories could not be removed.")

    async def set_enabled(self, user_id: str, value: bool) -> None:
        async with self.serial:
            await users.update_one(
                {"_id": ObjectId(user_id)},
                {"$set": {"memory_enabled": value}, "$inc": {"memory_revision": 1}},
            )

    async def drain(self) -> None:
        while True:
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
                    await asyncio.sleep(2)
            except asyncio.CancelledError:
                raise
            except Exception:
                logger.exception("Saved-memory background work failed")
                await asyncio.sleep(5)

    async def learn(self, source: dict) -> None:
        job = source["memory_job"]
        if job["attempts"] >= 2:
            await messages.update_one(
                {"_id": source["_id"]}, {"$set": {"memory_job.status": "failed"}}
            )
            return
        user = await users.find_one({"_id": source["user_id"], "is_active": True})
        if not user or not enabled(user) or revision(user) != job["revision"]:
            await messages.update_one(
                {"_id": source["_id"]}, {"$set": {"memory_job.status": "skipped"}}
            )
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
        tracker = None
        error = None
        cancelled = False
        try:
            async with self.serial:
                fresh = await users.find_one({"_id": user["_id"]})
                if not fresh or not enabled(fresh) or revision(fresh) != job["revision"]:
                    await messages.update_one(
                        {"_id": source["_id"]}, {"$set": {"memory_job.status": "skipped"}}
                    )
                    return
                tracker = self.engine.begin()
                future = asyncio.get_running_loop().run_in_executor(
                    self.executor,
                    lambda: self.add(
                        str(user["_id"]),
                        job["question"],
                        str(source["_id"]),
                        str(job["room_id"]),
                        True,
                    ),
                )
                try:
                    added = await asyncio.shield(future)
                except asyncio.CancelledError:
                    cancelled = True
                    added = await asyncio.shield(future)
                fresh = await users.find_one({"_id": user["_id"]})
                if not fresh or revision(fresh) != job["revision"]:
                    await asyncio.get_running_loop().run_in_executor(
                        self.executor, lambda: self._discard(added)
                    )
        except Exception as exc:
            error = exc
            logger.warning("Automatic saved-memory write failed", exc_info=True)
        usage = tracker.totals() if tracker else {}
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
        if cancelled:
            raise asyncio.CancelledError

    def _discard(self, records: list[dict]) -> None:
        for record in records:
            if self.engine.get(record["id"]):
                self.engine.delete(record["id"])


personal_memory = PersonalMemory()
