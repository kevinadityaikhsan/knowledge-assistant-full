"""Normalizes a spreadsheet's tables while it is indexed: the DuckDB file and the schema cards."""

import asyncio

import bson

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.spreadsheets import invalid
from knowledge_assistant.tables.layout import Layout
from knowledge_assistant.tables.store import card, card_text, value_limit, workbook
from knowledge_assistant.tables.structure import Table, confirm
from knowledge_assistant.usage.tracker import UsageTracker

# Table structures confirmed at once.
CONCURRENCY = 4
# The cards' share of a document record within MongoDB's 16 MB, leaving room for its other fields.
MAX_CARDS_BYTES = 12 * 1024 * 1024


def _fitted(tables: list[Table], vectors: list[list[float]]) -> list[dict]:
    """The cards with their embeddings, trimmed of labels then samples to fit MAX_CARDS_BYTES."""
    limit, samples = value_limit(len(tables)), True
    while True:
        cards = [card(index, table, limit) for index, table in enumerate(tables)]
        for found, vector in zip(cards, vectors, strict=True):
            found["embedding"] = vector
            if limit < value_limit(len(tables)) or not samples:
                found["cut"] = True
                found["samples"] = found["samples"] if samples else []
        if len(bson.encode({"tables": cards})) <= MAX_CARDS_BYTES:
            return cards
        if limit:
            limit //= 2
        elif samples:
            samples = False
        else:
            raise invalid("The workbook has more or wider tables than one document can index.")


async def index_tables(
    document: dict, layouts: list[Layout], notes: str, tracker: UsageTracker
) -> int:
    """Stores the tables of the worksheet layouts with their cards, and returns how many."""
    gate = asyncio.Semaphore(CONCURRENCY)

    async def confirmed(item: Layout) -> Table:
        async with gate:
            return await confirm(item, notes, tracker)

    tables = await gather_calls(confirmed(item) for item in layouts)
    cards = await asyncio.to_thread(
        lambda: [card(index, table, 0) for index, table in enumerate(tables)]
    )
    if cards:
        vectors = await embed("document", [card_text(found) for found in cards])
        cards = await asyncio.to_thread(_fitted, tables, vectors)
        data = await asyncio.to_thread(workbook, tables)
        await storage.put_file(str(document["_id"]), "tables", data)
    await documents.update_one({"_id": document["_id"]}, {"$set": {"tables": cards}})
    return len(cards)
