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
from knowledge_assistant.indexing.pipeline import failure, index_document
from knowledge_assistant.knowledge.graph_store import repair_entities
from knowledge_assistant.metrics import (
    DOCUMENTS_PROCESSED,
    DOCUMENTS_QUEUED,
    INDEXING_PROGRESS,
    MAINTENANCE_FAILURES,
)
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.shared.time import now

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
HEARTBEAT_SECONDS = 30
# Claims without a heartbeat for this interval are eligible for recovery.
ABANDONED_AFTER = timedelta(seconds=4 * HEARTBEAT_SECONDS)
MAINTENANCE_SECONDS = 60
METRICS_PORT = 9100
# A document that failed for a cause outside itself stops the queue until an admin acts on it.
STOPPED = {"status": "failed", "processing.stopped": True, "deleted_at": None}
STOPS = " Indexing is stopped until this document is retried or removed."


def _history(status: str, note: str | None = None) -> dict:
    return {"status": status, "at": now(), "by": WORKER, "note": note}


async def claim() -> dict | None:
    """The oldest queued document, or none while a failure stops the queue."""
    if await documents.find_one(STOPPED, {"_id": 1}):
        return None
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


async def fail_abandoned() -> None:
    """Fails each claim whose worker stopped, which stops the queue until an admin acts on it."""
    # shortcut: claims lack ownership tokens, so add claim checks before running more workers.
    cutoff = now() - ABANDONED_AFTER
    stale = {
        "status": "processing",
        "$or": [
            {"processing.heartbeat_at": {"$lt": cutoff}},
            {"processing.heartbeat_at": None, "processing.started_at": {"$lt": cutoff}},
        ],
    }
    note = "The worker stopped while indexing it." + STOPS
    result = await documents.update_many(
        stale,
        {
            "$set": {
                "status": "failed",
                "processing.stage": None,
                "processing.progress": None,
                "processing.error": note,
                "processing.stopped": True,
            },
            "$push": {"status_history": _history("failed", note)},
        },
    )
    if result.modified_count:
        logger.error("Failed %d documents whose worker stopped", result.modified_count)
        DOCUMENTS_PROCESSED.labels("failed").inc(result.modified_count)


async def finish_cleanup() -> None:
    """Finishes removing what retired documents left behind."""
    async for document in documents.find({"cleanup_pending": True}, {"_id": 1}):
        try:
            await clean_up(document["_id"])
        except Exception:
            logger.exception("Cleaning up %s failed", document["_id"])
            MAINTENANCE_FAILURES.labels("cleanup").inc()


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
                MAINTENANCE_FAILURES.labels("retire").inc()


async def maintain() -> None:
    await fail_abandoned()
    await finish_cleanup()
    await retire_superseded()
    async for document in documents.find({"search_sync_pending": True}, {"_id": 1}):
        try:
            await sync_search_state(document["_id"])
        except Exception:
            logger.exception("Search synchronization for %s remains pending", document["_id"])
            MAINTENANCE_FAILURES.labels("search_sync").inc()
    query = {"cleanup_entities.0": {"$exists": True}, "cleanup_pending": {"$ne": True}}
    async for document in documents.find(query, {"cleanup_entities": 1}):
        try:
            await repair_entities(str(document["_id"]), document["cleanup_entities"])
        except Exception:
            logger.exception("Entity metadata repair for %s remains pending", document["_id"])
            MAINTENANCE_FAILURES.labels("entity_repair").inc()


async def handle_failure(document: dict, error: Exception) -> None:
    """Fails the document at once, stopping the queue where the cause lies outside the document."""
    message = failure(error)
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
                "processing.round": document["processing"]["round"] + 1,
                "processing.stage": None,
                "processing.progress": None,
                "processing.error": None,
                "processing.queued_at": None,
            },
        )
        return
    # A client error, such as an invalid workbook, is the document's own, and other documents go on.
    stopped = not (isinstance(error, ApiError) and error.status < 500)
    message += STOPS if stopped else ""
    # A document that reached another status meanwhile, such as indexed, keeps it.
    result = await documents.update_one(
        {"_id": document["_id"], "status": "processing"},
        {
            "$set": {
                "status": "failed",
                "processing.stage": None,
                "processing.progress": None,
                "processing.error": message,
                "processing.stopped": stopped,
            },
            "$push": {"status_history": _history("failed", message)},
        },
    )
    if result.modified_count:
        DOCUMENTS_PROCESSED.labels("failed").inc()


async def hourly() -> None:
    """Reconciles stored uploads."""
    try:
        await clean_orphaned_uploads()
    except Exception:
        logger.exception("Stored upload reconciliation failed")
        MAINTENANCE_FAILURES.labels("upload_reconciliation").inc()


async def index_next() -> bool:
    """Indexes the oldest queued document, and whether there was one to claim."""
    DOCUMENTS_QUEUED.set(await documents.count_documents({"status": "queued"}))
    document = await claim()
    if document is None:
        return False
    logger.info("Indexing %s (attempt %d)", document["_id"], document["processing"]["attempts"])
    beat = asyncio.create_task(heartbeat(document["_id"]))
    try:
        await index_document(document)
        DOCUMENTS_PROCESSED.labels("indexed").inc()
    except Exception as error:
        logger.exception("Indexing %s failed", document["_id"])
        await handle_failure(document, error)
    finally:
        beat.cancel()
    return True


async def run() -> None:
    setup_logging()
    tracing.setup()
    start_http_server(METRICS_PORT)
    logger.info("Worker started")
    # Everything is due at once, as this clock may have started at any time before the worker.
    maintained = hourly_at = float("-inf")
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
            if await index_next():
                continue
        except Exception:
            logger.exception("The worker loop failed; it continues after the next poll")
            MAINTENANCE_FAILURES.labels("worker_loop").inc()
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(run())
