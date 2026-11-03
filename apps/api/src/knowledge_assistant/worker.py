"""Indexing worker: claims queued documents from MongoDB, one at a time, and indexes them.

The `documents` collection is the queue: a claim is one atomic update from `queued` to
`processing`, so several workers can run side by side. A worker beats on its claim while it
indexes; regular maintenance requeues claims that stopped beating, finishes interrupted cleanups
and retires versions that a newer one replaced.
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
from knowledge_assistant.documents.service import KNOWLEDGE_STATUSES, WORKER, clean_up, retire
from knowledge_assistant.indexing.graph_store import document_pages
from knowledge_assistant.indexing.knowledge import context
from knowledge_assistant.indexing.pipeline import index_document
from knowledge_assistant.indexing.suggest import document_facts, write_questions
from knowledge_assistant.indexing.summary import describe
from knowledge_assistant.metrics import DOCUMENTS_PROCESSED, DOCUMENTS_QUEUED
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.shared.time import now
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
MAX_ATTEMPTS = 3
HEARTBEAT_SECONDS = 30
# A claim that missed this many heartbeats belongs to a worker that stopped.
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
    # ponytail: liveness, not progress; a call that never returns keeps its claim. Add a watchdog on
    # processing.progress and stage changes if a stuck call ever shows up.
    while True:
        await asyncio.sleep(HEARTBEAT_SECONDS)
        await documents.update_one(
            {"_id": document_id, "status": "processing"},
            {"$set": {"processing.heartbeat_at": now()}},
        )


async def requeue_abandoned() -> None:
    """Puts a claim that stopped beating back in the queue, or fails it after its last attempt."""
    # ponytail: no claim token; a worker blocked for longer than ABANDONED_AFTER would share its
    # document with the next claim. Condition the status updates on a claim id if that can happen.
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
        result = await documents.update_many(
            {**stale, "processing.attempts": attempts},
            {
                "$set": {
                    "status": status,
                    "processing.stage": None,
                    "processing.progress": None,
                    "processing.error": note if status == "failed" else None,
                },
                "$push": {"status_history": _history(status, note)},
            },
        )
        if result.modified_count:
            logger.warning("Moved %d abandoned documents to %s", result.modified_count, status)
            if status == "failed":
                DOCUMENTS_PROCESSED.labels("failed").inc(result.modified_count)


async def finish_cleanup() -> None:
    """Finishes removing what retired documents left in the graph and in storage."""
    async for document in documents.find({"cleanup_pending": True}, {"_id": 1}):
        try:
            await clean_up(document["_id"])
        except Exception:
            logger.exception("Cleaning up %s failed", document["_id"])


SUPERSEDED = [
    {"$match": {"status": {"$in": list(KNOWLEDGE_STATUSES)}}},
    {"$sort": {"processing.finished_at": -1}},
    {"$group": {"_id": ["$space_id", "$filename_key"], "versions": {"$push": "$$ROOT"}}},
    {"$match": {"versions.1": {"$exists": True}}},
]


async def retire_superseded() -> None:
    """Retires the older versions of a name that an interrupted replacement left indexed."""
    async for group in await documents.aggregate(SUPERSEDED):
        newest, *older = group["versions"]
        for version in older:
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


async def describe_missing() -> None:
    """Writes the description of every indexed document that has none."""
    query = {"status": {"$in": list(KNOWLEDGE_STATUSES)}, "summary": None}
    async for document in documents.find(query):
        tracker = UsageTracker()
        try:
            pages = await document_pages(str(document["_id"]))
            summary = await describe(document["filename"], pages, tracker)
        except Exception:
            logger.exception("Describing %s failed", document["_id"])
            continue
        usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
        await documents.update_one(
            {"_id": document["_id"]}, {"$set": {"summary": summary}, "$inc": usage}
        )
        logger.info("Described %s", document["_id"])


async def suggest_missing() -> None:
    """Writes the questions of every indexed document that has none."""
    query = {"status": {"$in": list(KNOWLEDGE_STATUSES)}, "questions": None}
    async for document in documents.find(query):
        tracker = UsageTracker()
        facts = await document_facts(str(document["_id"]))
        await write_questions(document["_id"], context(document)["title"], facts, tracker)
        usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
        await documents.update_one({"_id": document["_id"]}, {"$inc": usage})
        logger.info("Wrote the questions of %s", document["_id"])


async def handle_failure(document: dict, error: Exception) -> None:
    message = f"{type(error).__name__}: {error}"[:300]
    final = document["processing"]["attempts"] >= MAX_ATTEMPTS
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
    if final and result.modified_count:
        DOCUMENTS_PROCESSED.labels("failed").inc()


async def run() -> None:
    setup_logging()
    tracing.setup()
    start_http_server(METRICS_PORT)
    await maintain()
    maintained = time.monotonic()
    await describe_missing()
    await suggest_missing()
    logger.info("Worker started")
    while True:
        if time.monotonic() - maintained > MAINTENANCE_SECONDS:
            await maintain()
            maintained = time.monotonic()
        DOCUMENTS_QUEUED.set(await documents.count_documents({"status": "queued"}))
        document = await claim()
        if document is None:
            await asyncio.sleep(POLL_SECONDS)
            continue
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


if __name__ == "__main__":
    asyncio.run(run())
