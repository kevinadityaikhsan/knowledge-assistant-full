"""Normalizes a spreadsheet's tables while it is indexed: the DuckDB file and the schema cards."""

import asyncio

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.tables.layout import Layout
from knowledge_assistant.tables.store import card, card_text, database, value_limit
from knowledge_assistant.tables.structure import Table, confirm
from knowledge_assistant.usage.tracker import UsageTracker

# Table structures confirmed at once.
CONCURRENCY = 4


async def index_tables(document: dict, layouts: list[Layout], tracker: UsageTracker) -> int:
    """Stores the tables of the worksheet layouts with their cards, and returns how many."""
    gate = asyncio.Semaphore(CONCURRENCY)

    async def confirmed(item: Layout) -> Table:
        async with gate:
            return await confirm(item, tracker)

    tables = await gather_calls(confirmed(item) for item in layouts)
    limit = value_limit(len(tables))
    cards = await asyncio.to_thread(
        lambda: [card(index, table, limit) for index, table in enumerate(tables)]
    )
    if cards:
        vectors = await embed("document", [card_text(found) for found in cards])
        for found, vector in zip(cards, vectors, strict=True):
            found["embedding"] = vector
        data = await asyncio.to_thread(database, tables)
        await storage.put_file(str(document["_id"]), "tables", data)
    await documents.update_one({"_id": document["_id"]}, {"$set": {"tables": cards}})
    return len(cards)
