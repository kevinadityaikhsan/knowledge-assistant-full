"""Rebuilds the knowledge graph from stored passages and kept answers, while the queue is empty."""

import argparse
import asyncio
import logging

from pymongo import ReturnDocument

from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.documents.service import KNOWLEDGE_STATUSES
from knowledge_assistant.indexing.conflicts import swept
from knowledge_assistant.indexing.extract import extract
from knowledge_assistant.indexing.knowledge import build_knowledge, context, write_knowledge
from knowledge_assistant.indexing.pipeline import Progress, run_stage, traced
from knowledge_assistant.indexing.suggest import write_questions
from knowledge_assistant.knowledge.graph_store import document_chunks
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)


async def rebuild_document(document: dict) -> None:
    """Extracts a document's passages again and replaces its knowledge, as a round of its own."""
    # A rebuild is a new attempt at the knowledge stages, so its runs stand in a round of their own.
    found = await documents.find_one_and_update(
        {"_id": document["_id"], "status": {"$in": list(KNOWLEDGE_STATUSES)}},
        {"$inc": {"processing.round": 1}},
        return_document=ReturnDocument.AFTER,
    )
    if found is None:
        raise ApiError(409, "INVALID_STATE", "The document is no longer available.")
    document = found
    chunks = await document_chunks(str(document["_id"]))

    async def extract_stage(tracker: UsageTracker, progress: Progress) -> list:
        return await extract(chunks, context(document), tracker, progress)

    checked = await run_stage(document, "extract", len(chunks), extract_stage, shown=False)

    async def merge_stage(tracker: UsageTracker, _: Progress) -> dict:
        return await build_knowledge(document, chunks, checked, tracker)

    knowledge = await run_stage(document, "merge", None, merge_stage, shown=False)

    async def write_stage(_: UsageTracker, __: Progress) -> bool:
        # A rebuild's questions are written afresh by its next stage.
        unasked = {"questions": None, "language": None}
        return await write_knowledge(document, knowledge, KNOWLEDGE_STATUSES, unasked)

    if not await run_stage(document, "write", None, write_stage, shown=False):
        return

    async def suggest_stage(tracker: UsageTracker, _: Progress) -> None:
        await write_questions(document["_id"], knowledge["facts"], tracker)

    await run_stage(document, "suggest", None, suggest_stage, shown=False)
    await traced(document, shown=False)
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
    # Regenerated statements need fresh conflict checks, while dismissed conflicts stay recorded.
    for space_id in sorted({document["space_id"] for document in found}):
        count, _ = await swept(space_id, replace_open=True)
        logger.info("%s: %d possible conflicts", space_id, count)
    await driver.close()


if __name__ == "__main__":
    setup_logging()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--space", help="rebuild one space's documents only")
    asyncio.run(main(parser.parse_args().space))
