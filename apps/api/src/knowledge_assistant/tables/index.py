"""Normalizes a spreadsheet's tables while it is indexed: the DuckDB file and the schema cards."""

import asyncio

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.spreadsheets import Sheet
from knowledge_assistant.tables.layout import layout
from knowledge_assistant.tables.store import card, card_text, database
from knowledge_assistant.tables.structure import confirm
from knowledge_assistant.usage.tracker import UsageTracker

# Table structures confirmed at once.
CONCURRENCY = 4


async def index_tables(document: dict, sheets: list[Sheet], tracker: UsageTracker) -> int:
    """Stores the document's tables and their cards, and returns how many it has."""
    layouts = [found for sheet in sheets if (found := layout(sheet))]
    gate = asyncio.Semaphore(CONCURRENCY)

    async def confirmed(item: object) -> object:
        async with gate:
            return await confirm(item, tracker)

    tables = await asyncio.gather(*(confirmed(item) for item in layouts))
    cards = [card(index, table) for index, table in enumerate(tables)]
    if cards:
        vectors = await embed("document", [card_text(found) for found in cards])
        for found, vector in zip(cards, vectors, strict=True):
            found["embedding"] = vector
    document_id = str(document["_id"])
    await storage.put_tables(document_id, await asyncio.to_thread(database, list(tables)))
    await documents.update_one({"_id": document["_id"]}, {"$set": {"tables": cards}})
    return len(cards)
