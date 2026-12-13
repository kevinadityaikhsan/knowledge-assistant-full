"""Neo4j writes for a document's chunks, entities and facts, its search state and its removal."""

import logging
from collections import Counter

from bson import ObjectId
from neo4j import AsyncManagedTransaction
from neo4j.exceptions import DriverError, Neo4jError
from pymongo import ReturnDocument

from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import driver, rows
from knowledge_assistant.knowledge.identity import canonical, identity_keys, pick_name
from knowledge_assistant.shared.errors import ApiError

logger = logging.getLogger(__name__)

WRITE_CHUNKS = """MERGE (d:Document {{id: $document_id}})
SET d.space_id = $space_id, d.filename = $filename
WITH d
UNWIND $chunks AS chunk
CREATE (c:{chunk} {{
  id: chunk.id, seq: chunk.seq, space_id: $space_id, document_id: $document_id, filename: $filename,
  page_start: chunk.page_start, page_end: chunk.page_end, section: chunk.section, text: chunk.text,
  worksheet: chunk.worksheet, cell_range: chunk.cell_range, cells: chunk.cells,
  kind: chunk.kind, extraction: chunk.extraction, extraction_key: chunk.extraction_key
}})
CREATE (c)-[:PART_OF]->(d)
WITH c, chunk
CALL db.create.setNodeVectorProperty(c, 'embedding', chunk.embedding)"""

WRITE_ENTITIES = """UNWIND $entities AS entity
WITH entity ORDER BY entity.id
MERGE (e:Entity {id: entity.id})
ON CREATE SET e.space_id = $space_id, e.name = entity.name, e.type = entity.type
SET e._metadata_lock = true
REMOVE e._metadata_lock"""

LOCK_ENTITIES = """UNWIND $ids AS id MATCH (e:Entity {id: id})
WITH e ORDER BY e.id
SET e._metadata_lock = true
REMOVE e._metadata_lock"""

WRITE_MENTIONS = """UNWIND $mentions AS m
MATCH (c:{chunk} {{id: m.chunk_id}}), (e:Entity {{id: m.entity_id}})
CREATE (c)-[:MENTIONS {{name: m.name, surface: m.surface, aliases: m.aliases, type: m.type,
                        description: m.description}}]->(e)"""

WRITE_FACTS = """UNWIND $facts AS fact
MATCH (c:{chunk} {{id: fact.chunk_id}}), (s:Entity {{id: fact.subject}})
CREATE (f:{fact} {{
  id: fact.id, space_id: $space_id, document_id: $document_id, chunk_id: fact.chunk_id,
  predicate: fact.predicate, value: fact.value, condition: fact.condition,
  statement: fact.statement, quote: fact.quote
}})
CREATE (c)-[:STATES]->(f), (f)-[:SUBJECT]->(s)
WITH f, fact
CALL db.create.setNodeVectorProperty(f, 'embedding', fact.embedding)
WITH f, fact WHERE fact.object IS NOT NULL
MATCH (o:Entity {{id: fact.object}})
CREATE (f)-[:OBJECT]->(o)"""

MENTIONED = """UNWIND $ids AS id
MATCH (e:Entity {id: id})
OPTIONAL MATCH (c)-[m:MENTIONS]->(e) WHERE c:Chunk OR c:InactiveChunk
RETURN e.id AS id, collect(m {.name, .surface, .aliases, .type}) AS mentions,
       collect(DISTINCT c.document_id) AS documents, collect(elementId(m)) AS mention_ids"""

UPDATE_ENTITIES = """UNWIND $rows AS row
MATCH (e:Entity {id: row.id})
WITH e, row ORDER BY e.id
SET e._metadata_lock = true
REMOVE e._metadata_lock
WITH e, row
OPTIONAL MATCH (c)-[m:MENTIONS]->(e) WHERE c:Chunk OR c:InactiveChunk
WITH e, row, collect(elementId(m)) AS current_mentions
WHERE size(current_mentions) = size(row.mention_ids)
  AND all(id IN current_mentions WHERE id IN row.mention_ids)
SET e.name = row.name, e.type = row.type, e.aliases = row.aliases, e.keys = row.keys,
    e.alias_text = row.alias_text, e.document_ids = row.documents
WITH e, row
CALL db.create.setNodeVectorProperty(e, 'embedding', row.embedding)
RETURN e.id AS id"""

# The lock waits for writes that add mentions, so the check sees their committed mentions.
DROP_ENTITIES = """UNWIND $ids AS id MATCH (e:Entity {id: id})
WITH e ORDER BY e.id
SET e._metadata_lock = true
REMOVE e._metadata_lock
WITH e WHERE NOT EXISTS { MATCH ()-[:MENTIONS]->(e) }
DELETE e"""

TOUCHED = """CALL () {
  MATCH (:Chunk {document_id: $document_id})-[:MENTIONS]->(e) RETURN e
  UNION
  MATCH (:InactiveChunk {document_id: $document_id})-[:MENTIONS]->(e) RETURN e
}
RETURN collect(e.id) AS ids"""

REMOVE_KNOWLEDGE = [
    "MATCH (f:Fact {document_id: $document_id}) DETACH DELETE f",
    "MATCH (f:InactiveFact {document_id: $document_id}) DETACH DELETE f",
    "MATCH (:Chunk {document_id: $document_id})-[m:MENTIONS]->() DELETE m",
    "MATCH (:InactiveChunk {document_id: $document_id})-[m:MENTIONS]->() DELETE m",
]

REMOVE_CHUNKS = [
    "MATCH (c:Chunk {document_id: $document_id}) DETACH DELETE c",
    "MATCH (c:InactiveChunk {document_id: $document_id}) DETACH DELETE c",
    "MATCH (d:Document {id: $document_id}) DETACH DELETE d",
]

CHUNKS = """CALL () {
  MATCH (c:Chunk {document_id: $document_id}) RETURN c
  UNION
  MATCH (c:InactiveChunk {document_id: $document_id}) RETURN c
}
RETURN c.id AS id, c.seq AS seq, c.text AS text, c.page_start AS page_start,
       c.page_end AS page_end, c.section AS section, c.worksheet AS worksheet,
       c.cell_range AS cell_range, c.cells AS cells, c.kind AS kind,
       c.extraction AS extraction, c.extraction_key AS extraction_key
ORDER BY seq, page_start"""

KEEP_EXTRACTION = """MATCH (c:Chunk|InactiveChunk {id: $id})
SET c.extraction = $extraction, c.extraction_key = $extraction_key"""

LOCK_DOCUMENT = """MATCH (d:Document {id: $document_id})
SET d._search_lock = true
REMOVE d._search_lock
RETURN coalesce(d.search_revision, -1) AS revision,
       EXISTS { MATCH (:Chunk)-[:PART_OF]->(d) } AS active"""


def labels(active: bool) -> dict[str, str]:
    return (
        {"chunk": "Chunk", "fact": "Fact"}
        if active
        else {"chunk": "InactiveChunk", "fact": "InactiveFact"}
    )


def entity_row(record: dict) -> dict | None:
    """An entity's name, type, aliases and keys from its mentions, or None without mentions."""
    mentions = [m for m in record["mentions"] if m]
    if not mentions:
        return None
    name = pick_name([m["name"] for m in mentions])
    aliases: dict[str, str] = {}
    for m in mentions:
        for alias in [m["name"], m["surface"], *m["aliases"]]:
            key = canonical(alias or "")
            if key and key != canonical(name):
                aliases.setdefault(key, alias)
    names = sorted(aliases.values())
    return {
        "id": record["id"],
        "name": name,
        "type": Counter(m["type"] for m in mentions).most_common(1)[0][0],
        "aliases": names,
        "keys": sorted(identity_keys([name, *names])),
        "alias_text": " · ".join(names),
        "documents": record["documents"],
    }


async def refresh_entities(ids: list[str]) -> None:
    """Derives the entities from their current mentions and deletes those no chunk mentions."""
    if not ids:
        return
    async with driver.session() as session:
        result = await session.run(MENTIONED, ids=ids)
        records = [record.data() async for record in result]
    rows = [
        {**row, "mention_ids": record["mention_ids"]}
        for record in records
        if (row := entity_row(record))
    ]
    gone = [record["id"] for record in records if not any(record["mentions"])]
    vectors = await embed(
        "document",
        [", ".join([row["name"], *row["aliases"]]) for row in rows],
        [row["type"] for row in rows],
    )
    for row, vector in zip(rows, vectors, strict=True):
        row["embedding"] = vector
    async with driver.session() as session:
        result = await session.run(UPDATE_ENTITIES, rows=rows)
        if set(await result.value("id")) != {row["id"] for row in rows}:
            raise RuntimeError("Entity mentions changed during metadata refresh.")
        await session.run(DROP_ENTITIES, ids=gone)


async def _write_knowledge(
    tx: AsyncManagedTransaction, document: dict, knowledge: dict, active: bool
) -> None:
    params = {"document_id": str(document["_id"]), "space_id": document["space_id"]}
    names = labels(active)
    await tx.run(WRITE_ENTITIES, entities=knowledge["entities"], **params)
    await tx.run(WRITE_MENTIONS.format(**names), mentions=knowledge["mentions"])
    await tx.run(WRITE_FACTS.format(**names), facts=knowledge["facts"], **params)


async def write_knowledge(document: dict, knowledge: dict, active: bool = True) -> None:
    """Writes a stored document's entities, mentions and facts, marking its entities for repair."""
    affected = [entity["id"] for entity in knowledge["entities"]]
    await documents.update_one(
        {"_id": document["_id"]}, {"$addToSet": {"cleanup_entities": {"$each": affected}}}
    )

    async def work(tx: AsyncManagedTransaction) -> None:
        await _write_knowledge(tx, document, knowledge, active)

    async with driver.session() as session:
        await session.execute_write(work)
    try:
        await repair_entities(str(document["_id"]), affected)
    except Exception:
        logger.exception("Entity metadata repair for %s remains pending", document["_id"])


async def repair_entities(document_id: str, affected: list[str]) -> None:
    await refresh_entities(affected)
    await documents.update_one(
        {"_id": ObjectId(document_id)}, {"$pull": {"cleanup_entities": {"$in": affected}}}
    )


async def replace_knowledge(document: dict, knowledge: dict) -> None:
    """Switch prepared facts and mentions together, preserving the chunks' current active state."""
    document_id = str(document["_id"])
    async with driver.session() as session:
        result = await session.run(TOUCHED, document_id=document_id)
        touched = (await result.single())["ids"]
        affected = sorted(set(touched) | {entity["id"] for entity in knowledge["entities"]})
        pending = await documents.find_one_and_update(
            {"_id": document["_id"], "status": {"$in": ["indexed", "inactive"]}},
            {"$addToSet": {"cleanup_entities": {"$each": affected}}},
            return_document=ReturnDocument.AFTER,
        )
        if pending is None:
            raise ApiError(409, "INVALID_STATE", "The document is no longer available for rebuild.")

        async def work(tx: AsyncManagedTransaction) -> None:
            result = await tx.run(LOCK_DOCUMENT, document_id=document_id)
            state = await result.single()
            if state is None:
                raise ApiError(409, "INVALID_STATE", "The document graph is no longer available.")
            await tx.run(LOCK_ENTITIES, ids=affected)
            for statement in REMOVE_KNOWLEDGE:
                await tx.run(statement, document_id=document_id)
            await _write_knowledge(tx, document, knowledge, state["active"])

        await session.execute_write(work)
    try:
        await repair_entities(document_id, pending.get("cleanup_entities", []))
    except Exception:
        logger.exception("Entity metadata repair for %s remains pending", document_id)


async def write_document(
    document: dict, chunks: list[dict], knowledge: dict, active: bool = True
) -> None:
    params = {
        "document_id": str(document["_id"]),
        "space_id": document["space_id"],
        "filename": document["filename"],
    }
    async with driver.session() as session:
        await session.run(WRITE_CHUNKS.format(**labels(active)), chunks=chunks, **params)
    await write_knowledge(document, knowledge, active)


async def keep_extraction(chunk: dict) -> None:
    """Holds an extraction on its chunk as soon as it returns, when the chunk is already stored."""
    # A lost save costs one later extraction, while a raised error would cancel the calls in flight.
    try:
        await rows(
            KEEP_EXTRACTION,
            id=chunk["id"],
            extraction=chunk["extraction"],
            extraction_key=chunk["extraction_key"],
        )
    except (DriverError, Neo4jError):
        logger.exception("Holding the extraction of chunk %s failed", chunk["id"])


async def document_chunks(document_id: str) -> list[dict]:
    """A stored document's chunks."""
    async with driver.session() as session:
        result = await session.run(CHUNKS, document_id=document_id)
        return [record.data() async for record in result]


async def set_searchable(document_id: str, searchable: bool, revision: int = 0) -> None:
    """Moves a document's chunks and facts between the searchable and the inactive labels."""
    old, new = labels(not searchable), labels(searchable)

    async def work(tx: AsyncManagedTransaction) -> None:
        result = await tx.run(LOCK_DOCUMENT, document_id=document_id)
        state = await result.single()
        if state is None:
            raise RuntimeError("The document graph is not available for search synchronization.")
        if state["revision"] > revision:
            return
        for kind in ("chunk", "fact"):
            await tx.run(
                f"MATCH (n:{old[kind]} {{document_id: $document_id}}) "
                f"REMOVE n:{old[kind]} SET n:{new[kind]}",
                document_id=document_id,
            )
        await tx.run(
            "MATCH (d:Document {id: $document_id}) SET d.search_revision = $revision",
            document_id=document_id,
            revision=revision,
        )

    # Switch chunk and fact labels in one transaction to keep their visibility consistent.
    async with driver.session() as session:
        await session.execute_write(work)


async def _remove(document_id: str, statements: list[str]) -> None:
    async with driver.session() as session:
        result = await session.run(TOUCHED, document_id=document_id)
        touched = (await result.single())["ids"]

        pending = await documents.find_one_and_update(
            {"_id": ObjectId(document_id)},
            {"$addToSet": {"cleanup_entities": {"$each": touched}}},
            return_document=ReturnDocument.AFTER,
        )
        if pending is None:
            raise RuntimeError("Cannot remove graph data without its document record")
        affected = pending.get("cleanup_entities", [])

        async def work(tx: AsyncManagedTransaction) -> None:
            await tx.run(LOCK_DOCUMENT, document_id=document_id)
            await tx.run(LOCK_ENTITIES, ids=affected)
            for statement in statements:
                await tx.run(statement, document_id=document_id)

        await session.execute_write(work)
    await repair_entities(document_id, affected)


async def remove_document(document_id: str) -> None:
    """Removes a document's chunks with everything they mention and state."""
    await _remove(document_id, REMOVE_KNOWLEDGE + REMOVE_CHUNKS)
