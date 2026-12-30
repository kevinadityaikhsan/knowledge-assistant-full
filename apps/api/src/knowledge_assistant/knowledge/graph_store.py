"""Neo4j writes for a document's chunks, entities and facts, its search state and its removal."""

import json
import logging

from bson import ObjectId
from neo4j import AsyncManagedTransaction
from pymongo import ReturnDocument

from knowledge_assistant.clients.mongo import activities, documents
from knowledge_assistant.clients.neo4j import driver, rows
from knowledge_assistant.knowledge.identity import commonest, names_of
from knowledge_assistant.lineage import activity, embedded, forgotten, recorded
from knowledge_assistant.metrics import MAINTENANCE_FAILURES
from knowledge_assistant.shared.errors import ApiError

logger = logging.getLogger(__name__)

WRITE_CHUNKS = """MERGE (d:Document {id: $document_id})
SET d.space_id = $space_id
WITH d
UNWIND $chunks AS chunk
CREATE (c:InactiveChunk {
  id: chunk.id, seq: chunk.seq, space_id: $space_id, document_id: $document_id, filename: $filename,
  page_start: chunk.page_start, page_end: chunk.page_end, section: chunk.section, text: chunk.text,
  seen: chunk.seen, worksheet: chunk.worksheet, cell_range: chunk.cell_range, cells: chunk.cells,
  kind: chunk.kind, table: chunk.table, title: chunk.title, row_labels: chunk.row_labels,
  unconfirmed: coalesce(chunk.unconfirmed, []), carried: coalesce(chunk.carried, []),
  activity: $activity
})
CREATE (c)-[:PART_OF]->(d)"""

WRITE_EMBEDDINGS = """UNWIND $chunks AS chunk
MATCH (c:InactiveChunk {id: chunk.id})
SET c.embedding_activity = $activity
WITH c, chunk
CALL db.create.setNodeVectorProperty(c, 'embedding', chunk.embedding)"""

WRITE_ENTITIES = """UNWIND $entities AS entity
WITH entity ORDER BY entity.id
MERGE (e:Entity {id: entity.id})
ON CREATE SET e.space_id = $space_id, e.name = entity.name, e.type = entity.type,
  e.kind = entity.kind
SET e._metadata_lock = true
REMOVE e._metadata_lock"""

LOCK_ENTITIES = """UNWIND $ids AS id MATCH (e:Entity {id: id})
WITH e ORDER BY e.id
SET e._metadata_lock = true
REMOVE e._metadata_lock"""

WRITE_MENTIONS = """UNWIND $mentions AS m
MATCH (c:{chunk} {{id: m.chunk_id}}), (e:Entity {{id: m.entity_id}})
CREATE (c)-[:MENTIONS {{
  name: m.name, surface: m.surface, aliases: m.aliases, type: m.type, kind: m.kind,
  activity: m.activity
}}]->(e)"""

WRITE_FACTS = """UNWIND $facts AS fact
MATCH (c:{chunk} {{id: fact.chunk_id}}), (s:Entity {{id: fact.subject}})
CREATE (f:{fact} {{
  id: fact.id, space_id: $space_id, document_id: $document_id,
  force: fact.force, action: fact.action, value: fact.value, constraints: fact.constraints,
  statement: fact.statement, quotes: fact.quotes, titles: fact.titles, activity: fact.activity
}})
CREATE (c)-[:STATES]->(f), (f)-[:SUBJECT]->(s)
WITH f, fact
CALL db.create.setNodeVectorProperty(f, 'embedding', fact.embedding)
CALL (f, fact) {{
  MATCH (o:Entity {{id: fact.object}})
  CREATE (f)-[:OBJECT]->(o)
}}
CALL (f, fact) {{
  MATCH (b:Entity {{id: fact.based_on}})
  CREATE (f)-[:BASED_ON]->(b)
}}
CALL (f, fact) {{
  MATCH (n:Entity) WHERE n.id IN fact.names
  CREATE (f)-[:NAMES]->(n)
}}"""

# An entity exists for indexing while a published passage mentions it, as readers see it too.
PUBLISHED = "EXISTS { MATCH (:Chunk)-[:MENTIONS]->(e) }"

# An entity's name, aliases, keys and vector come from published mentions, as readers see it.
MENTIONED = """UNWIND $ids AS id
MATCH (e:Entity {id: id})
OPTIONAL MATCH (c:Chunk)-[m:MENTIONS]->(e)
RETURN e.id AS id, e.space_id AS space_id,
       collect(m {.name, .surface, .aliases, .type, .kind}) AS mentions,
       collect(DISTINCT c.document_id) AS documents, collect(elementId(m)) AS mention_ids"""

UPDATE_ENTITIES = """UNWIND $rows AS row
MATCH (e:Entity {id: row.id})
WITH e, row ORDER BY e.id
SET e._metadata_lock = true
REMOVE e._metadata_lock
WITH e, row
OPTIONAL MATCH (c:Chunk)-[m:MENTIONS]->(e)
WITH e, row, collect(elementId(m)) AS current_mentions
WHERE size(current_mentions) = size(row.mention_ids)
  AND all(id IN current_mentions WHERE id IN row.mention_ids)
SET e.name = row.name, e.type = row.type, e.kind = row.kind, e.aliases = row.aliases,
    e.keys = row.keys,
    e.alias_text = row.alias_text, e.document_ids = row.documents, e.activity = $activity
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

SPACE_RUNS = """MATCH (e:Entity {space_id: $space_id})
RETURN collect(DISTINCT e.activity) AS runs"""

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
RETURN c.id AS id, c.seq AS seq, c.text AS text, c.seen AS seen, c.page_start AS page_start,
       c.page_end AS page_end, c.section AS section, c.worksheet AS worksheet,
       c.cell_range AS cell_range, c.cells AS cells, c.kind AS kind, c.table AS table,
       c.statements AS statements, c.statements_activity AS statements_activity,
       c.embedding_activity AS embedding_activity,
       c.unconfirmed AS unconfirmed, c.carried AS carried
ORDER BY seq, page_start"""

KEEP_EXTRACTIONS = """UNWIND $chunks AS chunk
MATCH (c:Chunk|InactiveChunk {id: chunk.id})
SET c.extraction_answer = chunk.answer, c.extraction_activity = $activity"""

KEEP_STATEMENTS = """UNWIND $chunks AS chunk
MATCH (c:Chunk|InactiveChunk {id: chunk.id})
SET c.statements = chunk.statements, c.statements_answer = chunk.answer,
    c.statements_activity = $activity"""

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
    """An entity's name, class, kind, aliases and keys from its mentions, or None without any."""
    mentions = [m for m in record["mentions"] if m]
    if not mentions:
        return None
    name, names, keys = names_of(mentions)
    return {
        "id": record["id"],
        "name": name,
        "type": commonest([m["type"] for m in mentions]),
        "kind": commonest([m.get("kind") for m in mentions]),
        "aliases": names,
        "keys": keys,
        "alias_text": " · ".join(names),
        "documents": record["documents"],
    }


class StaleMentions(RuntimeError):
    """A refresh read mentions that another write changed before the refresh could save them."""


# A refresh that meets a concurrent write reads the mentions again, up to this many times in all.
REFRESH_TRIES = 3


async def refresh_entities(ids: list[str]) -> None:
    """Derives the entities from their published mentions, deleting those no passage mentions."""
    records = await rows(MENTIONED, ids=ids) if ids else []
    if not records:
        return
    # A document's entities are of its one space, which the run that derives them is about.
    [space_id] = {record["space_id"] for record in records}
    async with recorded({"space": space_id}, "entities"):
        entities = [
            {**row, "mention_ids": record["mention_ids"]}
            for record in records
            if (row := entity_row(record))
        ]
        gone = [record["id"] for record in records if not any(record["mentions"])]
        vectors = await embedded(
            [", ".join([entity["name"], *entity["aliases"]]) for entity in entities],
            [entity["type"] for entity in entities],
        )
        for entity, vector in zip(entities, vectors, strict=True):
            entity["embedding"] = vector
        updated = await rows(UPDATE_ENTITIES, rows=entities, activity=activity())
        if {record["id"] for record in updated} != {entity["id"] for entity in entities}:
            raise StaleMentions("Entity mentions changed during metadata refresh.")
        await rows(DROP_ENTITIES, ids=gone)
    # An ended run no entity names any more goes, while one still running keeps its record.
    [named] = await rows(SPACE_RUNS, space_id=space_id)
    ended = {"subject.space": space_id, "name": "entities", "duration_ms": {"$exists": True}}
    await forgotten(
        [run for run in await activities.distinct("_id", ended) if run not in named["runs"]]
    )


async def _write_knowledge(
    tx: AsyncManagedTransaction, document: dict, knowledge: dict, active: bool
) -> None:
    params = {"document_id": str(document["_id"]), "space_id": document["space_id"]}
    names = labels(active)
    await tx.run(WRITE_ENTITIES, entities=knowledge["entities"], **params)
    await tx.run(WRITE_MENTIONS.format(**names), mentions=knowledge["mentions"])
    # A property holds no list of maps, so each fact's quotes and constraints are kept as JSON.
    facts = [
        {
            **fact,
            "quotes": json.dumps(fact["quotes"]),
            "constraints": json.dumps(fact["constraints"]),
        }
        for fact in knowledge["facts"]
    ]
    await tx.run(WRITE_FACTS.format(**names), facts=facts, **params)


async def repair_entities(document_id: str, affected: list[str]) -> None:
    """Refreshes the entities and clears their marker, reading again past a concurrent write."""
    for left in reversed(range(REFRESH_TRIES)):
        try:
            await refresh_entities(affected)
            break
        except StaleMentions:
            if not left:
                raise
    await documents.update_one(
        {"_id": ObjectId(document_id)}, {"$pull": {"cleanup_entities": {"$in": affected}}}
    )


async def replace_knowledge(document: dict, knowledge: dict) -> None:
    """Switches a document's facts and mentions together, as searchable as its chunks are."""
    document_id = str(document["_id"])
    [touched] = await rows(TOUCHED, document_id=document_id)
    affected = sorted(set(touched["ids"]) | {entity["id"] for entity in knowledge["entities"]})
    pending = await documents.find_one_and_update(
        {"_id": document["_id"], "status": {"$in": ["processing", "indexed", "inactive"]}},
        {"$addToSet": {"cleanup_entities": {"$each": affected}}},
        return_document=ReturnDocument.AFTER,
    )
    if pending is None:
        raise ApiError(409, "INVALID_STATE", "The document is no longer available.")

    async def work(tx: AsyncManagedTransaction) -> None:
        result = await tx.run(LOCK_DOCUMENT, document_id=document_id)
        state = await result.single()
        if state is None:
            raise ApiError(409, "INVALID_STATE", "The document graph is no longer available.")
        await tx.run(LOCK_ENTITIES, ids=affected)
        for statement in REMOVE_KNOWLEDGE:
            await tx.run(statement, document_id=document_id)
        await _write_knowledge(tx, document, knowledge, state["active"])

    async with driver.session() as session:
        await session.execute_write(work)
    try:
        await repair_entities(document_id, pending.get("cleanup_entities", []))
    except Exception:
        logger.exception("Entity metadata repair for %s remains pending", document_id)
        MAINTENANCE_FAILURES.labels("entity_repair").inc()


async def store_chunks(document: dict, chunks: list[dict]) -> None:
    """Stores a document's passages together, hidden from search until the document is published."""
    await rows(
        WRITE_CHUNKS,
        chunks=chunks,
        document_id=str(document["_id"]),
        space_id=document["space_id"],
        filename=document["filename"],
        activity=activity(),
    )


async def store_embeddings(chunks: list[dict]) -> None:
    vectors = [{"id": chunk["id"], "embedding": chunk["embedding"]} for chunk in chunks]
    await rows(WRITE_EMBEDDINGS, chunks=vectors, activity=activity())


async def keep_extractions(chunks: list[dict]) -> None:
    """Names on the chunks, in one write, the kept answers their mentions and facts came from."""
    found = [{"id": c["id"], "answer": c["extraction_answer"]} for c in chunks]
    await rows(KEEP_EXTRACTIONS, chunks=found, activity=activity())


async def keep_statements(chunks: list[dict]) -> None:
    """Holds the chunks' statements, in one write, beside the kept answers they were cut from."""
    found = [
        {"id": c["id"], "statements": c["statements"], "answer": c["statements_answer"]}
        for c in chunks
    ]
    await rows(KEEP_STATEMENTS, chunks=found, activity=activity())


async def document_chunks(document_id: str) -> list[dict]:
    """A stored document's chunks."""
    return await rows(CHUNKS, document_id=document_id)


async def set_searchable(document_id: str, searchable: bool, revision: int = 0) -> None:
    """Moves a document's chunks and facts between the labels, then refreshes what they name."""
    old, new = labels(not searchable), labels(searchable)
    [touched] = await rows(TOUCHED, document_id=document_id)
    # Publication changes which mentions are published, so the entities are marked before it.
    await documents.update_one(
        {"_id": ObjectId(document_id)},
        {"$addToSet": {"cleanup_entities": {"$each": touched["ids"]}}},
    )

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
    try:
        await repair_entities(document_id, touched["ids"])
    except Exception:
        logger.exception("Entity metadata repair for %s remains pending", document_id)
        MAINTENANCE_FAILURES.labels("entity_repair").inc()


async def remove_document(document_id: str) -> None:
    """Removes a document's chunks with everything they mention and state."""
    [touched] = await rows(TOUCHED, document_id=document_id)
    pending = await documents.find_one_and_update(
        {"_id": ObjectId(document_id)},
        {"$addToSet": {"cleanup_entities": {"$each": touched["ids"]}}},
        return_document=ReturnDocument.AFTER,
    )
    if pending is None:
        raise RuntimeError("Cannot remove graph data without its document record")
    affected = pending.get("cleanup_entities", [])

    async def work(tx: AsyncManagedTransaction) -> None:
        await tx.run(LOCK_DOCUMENT, document_id=document_id)
        await tx.run(LOCK_ENTITIES, ids=affected)
        for statement in REMOVE_KNOWLEDGE + REMOVE_CHUNKS:
            await tx.run(statement, document_id=document_id)

    async with driver.session() as session:
        await session.execute_write(work)
    await repair_entities(document_id, affected)
