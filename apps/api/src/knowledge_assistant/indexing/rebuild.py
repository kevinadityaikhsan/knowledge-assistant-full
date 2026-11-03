"""Rebuilds the knowledge graph from stored chunks, without OCR, oldest document first, writes
each document's questions again from its new facts, and looks for conflicts again.

Without a space, the whole graph's entities and facts are cleared first. Run in the worker
container while the indexing queue is empty:
    python -m knowledge_assistant.indexing.rebuild [--space finance]
"""

import argparse
import asyncio
import logging

from knowledge_assistant.clients.mongo import conflicts, documents
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.documents.service import KNOWLEDGE_STATUSES
from knowledge_assistant.indexing.conflicts import find_conflicts
from knowledge_assistant.indexing.extract import extract
from knowledge_assistant.indexing.graph_store import (
    document_chunks,
    remove_knowledge,
    write_knowledge,
)
from knowledge_assistant.indexing.knowledge import build_knowledge, context
from knowledge_assistant.indexing.suggest import write_questions
from knowledge_assistant.shared.logging import setup_logging
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

CLEAR = [
    "MATCH (e:Entity) DETACH DELETE e",
    "MATCH (f:Fact) DETACH DELETE f",
    "MATCH (f:InactiveFact) DETACH DELETE f",
]


async def _no_progress(_: int) -> None:
    return None


async def rebuild_document(document: dict) -> None:
    document_id = str(document["_id"])
    chunks, active = await document_chunks(document_id)
    await remove_knowledge(document_id)
    tracker = UsageTracker()
    extractions = await extract(chunks, context(document), tracker, _no_progress)
    knowledge = await build_knowledge(document, chunks, extractions, tracker)
    await write_knowledge(document, knowledge, active)
    await write_questions(document["_id"], context(document)["title"], knowledge["facts"], tracker)
    usage = {f"usage.{key}": value for key, value in tracker.totals().items()}
    await documents.update_one(
        {"_id": document["_id"]}, {"$set": {"knowledge": knowledge["stats"]}, "$inc": usage}
    )
    logger.info("Rebuilt %s: %s", document["filename"], knowledge["stats"])


async def main(space: str | None) -> None:
    if space is None:
        async with driver.session() as session:
            for statement in CLEAR:
                await session.run(statement)
    query: dict = {"status": {"$in": list(KNOWLEDGE_STATUSES)}}
    if space:
        query["space_id"] = space
    found = await documents.find(query).sort("processing.finished_at", 1).to_list()
    for document in found:
        await rebuild_document(document)
    # New facts word their statements anew, so open conflicts are found again; dismissed ones stay.
    for space_id in sorted({document["space_id"] for document in found}):
        await conflicts.delete_many({"space_id": space_id, "status": "open"})
        count = await find_conflicts(space_id, None, UsageTracker())
        logger.info("%s: %d possible conflicts", space_id, count)
    await driver.close()


if __name__ == "__main__":
    setup_logging()
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--space", help="rebuild one space's documents only")
    asyncio.run(main(parser.parse_args().space))
