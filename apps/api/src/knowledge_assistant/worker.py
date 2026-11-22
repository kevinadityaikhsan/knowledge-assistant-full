"""Indexing worker: claims queued documents from MongoDB, one at a time, and indexes them.

The `documents` collection is the queue: a claim atomically changes `queued` to `processing`.
Heartbeats record claim liveness. Maintenance requeues abandoned claims, completes cleanup,
retries search-state synchronization and entity repair, and retires confirmed predecessors.
"""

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
    GRAPH_STATUSES,
    KNOWLEDGE_STATUSES,
    WORKER,
    change_status,
    clean_graph,
    clean_orphaned_uploads,
    clean_up,
    retire,
    sync_search_state,
)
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
MAX_ATTEMPTS = 3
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
            # Each attempt starts by removing what an earlier one left in the graph.
            "$unset": {"graph_cleanup_pending": ""},
            "$inc": {"processing.attempts": 1},
            "$push": {"status_history": _history("processing")},
        },
        sort=[("processing.queued_at", 1)],
        return_document=ReturnDocument.AFTER,
    )


async def heartbeat(document_id: ObjectId) -> None:
    """Shows that the claim on a document is alive while it is indexed; a failed write is retried
    at the next beat."""
    # shortcut: a stalled call keeps its claim until the call's timeout, and the progress gauge
    # makes it visible to alerts; add a watchdog that aborts stalled stages for unattended use.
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
    # shortcut: claims lack ownership tokens; add claim-ID checks before increasing worker count.
    cutoff = now() - ABANDONED_AFTER
    stale = {
        "status": "processing",
        "$or": [
            {"processing.heartbeat_at": {"$lt": cutoff}},
            {"processing.heartbeat_at": None, "processing.started_at": {"$lt": cutoff}},
        ],
    }
    note = "The worker stopped while indexing it."
    for status, attempts in (("failed", {"$gte": MAX_ATTEMPTS}), ("queued", {"$lt": MAX_ATTEMPTS})):
        final = status == "failed"
        result = await documents.update_many(
            {**stale, "processing.attempts": attempts},
            {
                "$set": {
                    "status": status,
                    "processing.stage": None,
                    "processing.progress": None,
                    "processing.error": note if final else None,
                    **({"graph_cleanup_pending": True} if final else {}),
                },
                "$push": {"status_history": _history(status, note)},
            },
        )
        if result.modified_count:
            logger.warning("Moved %d abandoned documents to %s", result.modified_count, status)
            if status == "failed":
                DOCUMENTS_PROCESSED.labels("failed").inc(result.modified_count)


async def finish_cleanup() -> None:
    """Finishes removing what retired documents left in the graph and in storage, and what
    unfinished indexing attempts left in the graph."""
    async for document in documents.find({"cleanup_pending": True}, {"_id": 1}):
        try:
            await clean_up(document["_id"])
        except Exception:
            logger.exception("Cleaning up %s failed", document["_id"])
    unfinished = {"graph_cleanup_pending": True, "status": {"$nin": list(GRAPH_STATUSES)}}
    async for document in documents.find(unfinished, {"_id": 1}):
        try:
            await clean_graph(document["_id"])
        except Exception:
            logger.exception("Removing the graph data of %s failed", document["_id"])


SUPERSEDED = [
    {"$match": {"status": {"$in": list(KNOWLEDGE_STATUSES)}}},
    {
        "$project": {
            "space_id": 1,
            "filename_key": 1,
            "processing.finished_at": 1,
            "status": 1,
            "replacement_ids": 1,
        }
    },
    {"$sort": {"processing.finished_at": -1}},
    {"$group": {"_id": ["$space_id", "$filename_key"], "versions": {"$push": "$$ROOT"}}},
    {"$match": {"versions.1": {"$exists": True}}},
]


async def retire_superseded() -> None:
    """Retires the older versions of a name that an interrupted replacement left indexed."""
    async for group in await documents.aggregate(SUPERSEDED):
        newest, *older = group["versions"]
        for version in older:
            if version["_id"] not in newest.get("replacement_ids", []):
                logger.warning("Replacement of %s has not been confirmed", version["_id"])
                continue
            try:
                await retire(
                    version,
                    KNOWLEDGE_STATUSES,
                    "replaced",
                    WORKER,
                    extra={"replaced_by": newest["_id"], "replaced_at": now()},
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


async def suggest_missing() -> None:
    """Writes the questions of every indexed document that has none."""
    query = {"status": {"$in": list(KNOWLEDGE_STATUSES)}, "questions": None}
    async for document in documents.find(query):
        tracker = UsageTracker()
        try:
            facts = await document_facts(str(document["_id"]))
            await write_questions(document["_id"], context(document)["title"], facts, tracker)
            logger.info("Wrote the questions of %s", document["_id"])
        except Exception:
            logger.exception("Writing missing questions for %s failed", document["_id"])
        finally:
            usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
            await documents.update_one({"_id": document["_id"]}, {"$inc": usage})


async def handle_failure(document: dict, error: Exception) -> None:
    """Requeues a failed attempt, or ends indexing and removes what it left in the graph."""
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
                "graph_cleanup_pending": True,
            },
        )
        await _clean_graph(document["_id"])
        return
    # A client error, such as an invalid workbook, fails the same way on every attempt.
    final = document["processing"]["attempts"] >= MAX_ATTEMPTS or (
        isinstance(error, ApiError) and error.status < 500
    )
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
                **({"graph_cleanup_pending": True} if final else {}),
            },
            "$push": {"status_history": _history(status, message)},
        },
    )
    if final and result.modified_count:
        DOCUMENTS_PROCESSED.labels("failed").inc()
        await _clean_graph(document["_id"])


async def _clean_graph(document_id: ObjectId) -> None:
    try:
        await clean_graph(document_id)
    except Exception:
        logger.exception("Removing the graph data of %s remains pending", document_id)


async def hourly() -> None:
    """Reconciles stored uploads and writes the questions that optional stages left out."""
    for work, name in (
        (clean_orphaned_uploads, "Stored upload reconciliation"),
        (suggest_missing, "Writing missing questions"),
    ):
        try:
            await work()
        except Exception:
            logger.exception("%s failed", name)


async def index_next() -> bool:
    """Indexes the oldest queued document; False when the queue is empty."""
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
    maintained = hourly_at = 0.0
    while True:
        INDEXING_PROGRESS.set_to_current_time()
        # A store that fails briefly costs one poll; the loop and its maintenance carry on.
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
        await asyncio.sleep(POLL_SECONDS)


if __name__ == "__main__":
    asyncio.run(run())
