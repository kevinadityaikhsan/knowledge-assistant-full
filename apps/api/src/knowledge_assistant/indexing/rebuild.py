"""Rebuilds the knowledge graph from stored chunks, without OCR, oldest document first, writes
each document's questions again from its new facts, and looks for conflicts again.

Each document's replacement knowledge is prepared before its facts switch in one transaction.
Run in the worker container while the indexing queue is empty:
    python -m knowledge_assistant.indexing.rebuild [--space default]
"""

import argparse
import asyncio
import logging

from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.documents.service import KNOWLEDGE_STATUSES
from knowledge_assistant.indexing.conflicts import find_conflicts
from knowledge_assistant.indexing.extract import extract
from knowledge_assistant.indexing.knowledge import build_knowledge, context
from knowledge_assistant.indexing.suggest import write_questions
from knowledge_assistant.knowledge.graph_store import (
    document_chunks,
    replace_knowledge,
)
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)


async def _no_progress(_: int) -> None:
    return None


async def rebuild_document(document: dict) -> None:
    document_id = str(document["_id"])
    chunks = await document_chunks(document_id)
    tracker = UsageTracker()
    try:
        extractions = await extract(chunks, context(document), tracker, _no_progress)
        knowledge = await build_knowledge(document, chunks, extractions, tracker)
        await replace_knowledge(document, knowledge)
        saved = await documents.update_one(
            {"_id": document["_id"], "status": {"$in": list(KNOWLEDGE_STATUSES)}},
            {"$set": {"knowledge": knowledge["stats"], "questions": None, "language": None}},
        )
        if not saved.matched_count:
            return
        try:
            await write_questions(
                document["_id"], context(document)["title"], knowledge["facts"], tracker
            )
        except Exception:
            logger.exception("Writing rebuilt questions for %s failed", document_id)
    finally:
        usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
        await documents.update_one({"_id": document["_id"]}, {"$inc": usage})
    logger.info("Rebuilt %s: %s", document["filename"], knowledge["stats"])


async def main(space: str | None) -> None:
    if await documents.count_documents({"status": {"$in": ["queued", "processing"]}}):
        raise RuntimeError("Wait for the indexing queue to finish before rebuilding.")
    query: dict = {"status": {"$in": list(KNOWLEDGE_STATUSES)}}
    if space:
        query["space_id"] = space
    found = await documents.find(query).sort("processing.finished_at", 1).to_list()
    for document in found:
        try:
            await rebuild_document(document)
        except ApiError as error:
            if error.code != "INVALID_STATE":
                raise
            logger.warning("Skipped %s, which is no longer indexed", document["filename"])
    # Regenerated statements require fresh conflict checks; dismissed conflicts remain recorded.
    for space_id in sorted({document["space_id"] for document in found}):
        count = await find_conflicts(space_id, None, UsageTracker(), replace_open=True)
        logger.info("%s: %d possible conflicts", space_id, count)
    await driver.close()


if __name__ == "__main__":
    setup_logging()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--space", help="rebuild one space's documents only")
    asyncio.run(main(parser.parse_args().space))
