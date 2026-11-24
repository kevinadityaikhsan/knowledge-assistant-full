"""Normalizes a spreadsheet's tables while it is indexed: the DuckDB file and the schema cards."""

import asyncio

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.spreadsheets import Sheet
from knowledge_assistant.tables.layout import Layout, layout
from knowledge_assistant.tables.store import card, card_text, database
from knowledge_assistant.tables.structure import Table, confirm
from knowledge_assistant.usage.tracker import UsageTracker

# Table structures confirmed at once.
CONCURRENCY = 4


async def index_tables(document: dict, sheets: list[Sheet], tracker: UsageTracker) -> int:
    """Stores the document's tables and their cards, and returns how many it has; a document
    without tables stores an empty card list and no file."""
    layouts = await asyncio.to_thread(lambda: [found for s in sheets if (found := layout(s))])
    gate = asyncio.Semaphore(CONCURRENCY)

    async def confirmed(item: Layout) -> Table:
        async with gate:
            return await confirm(item, tracker)

    tables = await gather_calls(confirmed(item) for item in layouts)
    cards = [card(index, table) for index, table in enumerate(tables)]
    if cards:
        vectors = await embed("document", [card_text(found) for found in cards])
        for found, vector in zip(cards, vectors, strict=True):
            found["embedding"] = vector
        data = await asyncio.to_thread(database, tables)
        await storage.put_file(str(document["_id"]), "tables", data)
    await documents.update_one({"_id": document["_id"]}, {"$set": {"tables": cards}})
    return len(cards)
