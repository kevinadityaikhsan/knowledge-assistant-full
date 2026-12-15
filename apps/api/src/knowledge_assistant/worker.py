"""The indexing worker, which claims queued documents one at a time and maintains the rest."""

import asyncio
import logging
import time
from datetime import timedelta

from bson import ObjectId
from prometheus_client import start_http_server
from pymongo import ReturnDocument

from knowledge_assistant import tracing
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.service import (
    KNOWLEDGE_STATUSES,
    WORKER,
    change_status,
    clean_orphaned_uploads,
    clean_up,
    retire,
    sync_search_state,
)
from knowledge_assistant.indexing.conflicts import check_new_document
from knowledge_assistant.indexing.knowledge import context
from knowledge_assistant.indexing.pipeline import index_document
from knowledge_assistant.indexing.suggest import document_facts, write_questions
from knowledge_assistant.knowledge.graph_store import repair_entities
from knowledge_assistant.metrics import DOCUMENTS_PROCESSED, DOCUMENTS_QUEUED, INDEXING_PROGRESS
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
# How long the queue rests after a document's first and second failed attempt, before its last.
RETRY_SECONDS = (60, 600)
HEARTBEAT_SECONDS = 30
# Claims without a heartbeat for this interval are eligible for recovery.
ABANDONED_AFTER = timedelta(seconds=4 * HEARTBEAT_SECONDS)
MAINTENANCE_SECONDS = 60
METRICS_PORT = 9100


def _history(status: str, note: str | None = None) -> dict:
    return {"status": status, "at": now(), "by": WORKER, "note": note}


async def claim() -> dict | None:
    claimed = now()
    return await documents.find_one_and_update(
        {"status": "queued", "deleted_at": None},
        {
            "$set": {
                "status": "processing",
                "processing.started_at": claimed,
                "processing.heartbeat_at": claimed,
            },
            "$inc": {"processing.attempts": 1},
            "$push": {"status_history": _history("processing")},
        },
        sort=[("processing.queued_at", 1)],
        return_document=ReturnDocument.AFTER,
    )


async def heartbeat(document_id: ObjectId) -> None:
    """Shows that the claim on a document is alive while it is indexed."""
    # shortcut: a stalled call holds its claim until it times out, so add a watchdog if unattended.
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        try:
            await documents.update_one(
                {"_id": document_id, "status": "processing"},
                {"$set": {"processing.heartbeat_at": now()}},
            )
        except Exception:
            logger.warning("Heartbeat for %s failed", document_id, exc_info=True)


async def requeue_abandoned() -> None:
    """Requeue expired claims, or fail those that exhausted their attempts."""
    # shortcut: claims lack ownership tokens, so add claim checks before running more workers.
    cutoff = now() - ABANDONED_AFTER
    stale = {
        "status": "processing",
        "$or": [
            {"processing.heartbeat_at": {"$lt": cutoff}},
            {"processing.heartbeat_at": None, "processing.started_at": {"$lt": cutoff}},
        ],
    }
    note = "The worker stopped while indexing it."
    for status, attempts in (
        ("failed", {"$gt": len(RETRY_SECONDS)}),
        ("queued", {"$lte": len(RETRY_SECONDS)}),
    ):
        final = status == "failed"
        result = await documents.update_many(
            {**stale, "processing.attempts": attempts},
            {
                "$set": {
                    "status": status,
                    "processing.stage": None,
                    "processing.progress": None,
                    "processing.error": note if final else None,
                },
                "$push": {"status_history": _history(status, note)},
            },
        )
        if result.modified_count:
            logger.warning("Moved %d abandoned documents to %s", result.modified_count, status)
            if status == "failed":
                DOCUMENTS_PROCESSED.labels("failed").inc(result.modified_count)


async def finish_cleanup() -> None:
    """Finishes removing what retired documents left behind."""
    async for document in documents.find({"cleanup_pending": True}, {"_id": 1}):
        try:
            await clean_up(document["_id"])
        except Exception:
            logger.exception("Cleaning up %s failed", document["_id"])


async def retire_superseded() -> None:
    """Retires the confirmed older versions that an interrupted replacement left indexed."""
    knowledge = {"$in": list(KNOWLEDGE_STATUSES)}
    async for newer in documents.find(
        {"status": knowledge, "replacement_ids.0": {"$exists": True}}, {"replacement_ids": 1}
    ):
        replaced = {"_id": {"$in": newer["replacement_ids"]}, "status": knowledge}
        async for version in documents.find(replaced, {"status": 1}):
            try:
                await retire(
                    version,
                    KNOWLEDGE_STATUSES,
                    "replaced",
                    WORKER,
                    extra={"replaced_by": newer["_id"], "replaced_at": now()},
                )
            except Exception:
                logger.exception("Retiring %s failed", version["_id"])


async def maintain() -> None:
    await requeue_abandoned()
    await finish_cleanup()
    await retire_superseded()
    async for document in documents.find({"search_sync_pending": True}, {"_id": 1}):
        try:
            await sync_search_state(document["_id"])
        except Exception:
            logger.exception("Search synchronization for %s remains pending", document["_id"])
    query = {"cleanup_entities.0": {"$exists": True}, "cleanup_pending": {"$ne": True}}
    async for document in documents.find(query, {"cleanup_entities": 1}):
        try:
            await repair_entities(str(document["_id"]), document["cleanup_entities"])
        except Exception:
            logger.exception("Entity metadata repair for %s remains pending", document["_id"])


async def _questions(document: dict, tracker: UsageTracker) -> None:
    facts = await document_facts(str(document["_id"]))
    await write_questions(document["_id"], context(document)["title"], facts, tracker)


async def _conflicts(document: dict, tracker: UsageTracker) -> None:
    await check_new_document(document, [], tracker)


async def finish_documents() -> None:
    """Writes the questions and checks the contradictions that indexing left for later."""
    for missing, work in (("questions", _questions), ("conflicts_checked_at", _conflicts)):
        query = {"status": {"$in": list(KNOWLEDGE_STATUSES)}, missing: None}
        async for document in documents.find(query):
            tracker = UsageTracker()
            try:
                await work(document, tracker)
                logger.info("Added the missing %s of %s", missing, document["_id"])
            except Exception:
                logger.exception("Adding the missing %s of %s failed", missing, document["_id"])
            finally:
                usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
                await documents.update_one({"_id": document["_id"]}, {"$inc": usage})


async def handle_failure(document: dict, error: Exception) -> float:
    """Requeues a failed attempt or ends indexing, and returns how long the queue rests for it."""
    message = f"{type(error).__name__}: {error}"[:300]
    if isinstance(error, ApiError) and error.code == "REPLACE_CONFIRMATION_REQUIRED":
        await change_status(
            document,
            ("processing",),
            "pending_review",
            WORKER,
            note=error.message,
            extra={
                "reviewed_by": None,
                "reviewed_at": None,
                "processing.attempts": 0,
                "processing.stage": None,
                "processing.progress": None,
                "processing.error": None,
                "processing.queued_at": None,
            },
        )
        return 0
    # A client error, such as an invalid workbook, fails the same way on every attempt.
    attempts = document["processing"]["attempts"]
    final = attempts > len(RETRY_SECONDS) or (isinstance(error, ApiError) and error.status < 500)
    status = "failed" if final else "queued"
    # A document that reached another status meanwhile, such as indexed, keeps it.
    result = await documents.update_one(
        {"_id": document["_id"], "status": "processing"},
        {
            "$set": {
                "status": status,
                "processing.stage": None,
                "processing.progress": None,
                "processing.error": message,
            },
            "$push": {"status_history": _history(status, message)},
        },
    )
    if not result.modified_count:
        return 0
    if final:
        DOCUMENTS_PROCESSED.labels("failed").inc()
        return 0
    # The whole queue rests, as a service that fails one document would fail the next ones too.
    return RETRY_SECONDS[attempts - 1]


async def hourly() -> None:
    """Reconciles stored uploads and finishes what indexing left for later."""
    for work, name in (
        (clean_orphaned_uploads, "Stored upload reconciliation"),
        (finish_documents, "Finishing indexed documents"),
    ):
        try:
            await work()
        except Exception:
            logger.exception("%s failed", name)


async def index_next() -> float | None:
    """Indexes the oldest queued document and returns the queue's rest, or None when it is empty."""
    DOCUMENTS_QUEUED.set(await documents.count_documents({"status": "queued"}))
    document = await claim()
    if document is None:
        return None
    logger.info("Indexing %s (attempt %d)", document["_id"], document["processing"]["attempts"])
    beat = asyncio.create_task(heartbeat(document["_id"]))
    try:
        await index_document(document)
        DOCUMENTS_PROCESSED.labels("indexed").inc()
        return 0
    except Exception as error:
        logger.exception("Indexing %s failed", document["_id"])
        return await handle_failure(document, error)
    finally:
        beat.cancel()


async def run() -> None:
    setup_logging()
    tracing.setup()
    start_http_server(METRICS_PORT)
    logger.info("Worker started")
    maintained = hourly_at = resume_at = 0.0
    while True:
        INDEXING_PROGRESS.set_to_current_time()
        # A store that fails briefly costs one poll while the loop carries on.
        try:
            if time.monotonic() - hourly_at > 3600:
                await hourly()
                hourly_at = time.monotonic()
            if time.monotonic() - maintained > MAINTENANCE_SECONDS:
                await maintain()
                maintained = time.monotonic()
            if time.monotonic() >= resume_at:
                rest = await index_next()
                if rest == 0:
                    continue
                resume_at = time.monotonic() + (rest or 0)
        except Exception:
            logger.exception("The worker loop failed; it continues after the next poll")
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(run())
