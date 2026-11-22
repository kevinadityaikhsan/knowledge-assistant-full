"""Public graph metadata derived only from the documents eligible for active search."""

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.knowledge.graph_store import entity_row

ENTITY_METADATA = """UNWIND $ids AS id
MATCH (e:Entity {id: id})<-[m:MENTIONS]-(c:Chunk)
WHERE c.document_id IN $published_ids
RETURN e.id AS id, collect(m {.name, .surface, .aliases, .type}) AS mentions,
       collect(DISTINCT c.document_id) AS documents"""


FACT_FIELDS = """f.id AS id, f.predicate AS predicate, f.value AS value, f.condition AS condition,
f.statement AS statement, f.quote AS quote, c.document_id AS document_id,
c.filename AS filename, c.page_start AS page, s {.id, .name, .type} AS subject,
o {.id, .name, .type} AS object"""


ENDS = """MATCH (f)-[:SUBJECT]->(s:Entity)
OPTIONAL MATCH (f)-[:OBJECT]->(o:Entity)"""


async def published_ids(space_id: str, document_id: str | None = None) -> list[str]:
    query: dict = {"space_id": space_id, "status": "indexed"}
    if document_id is not None:
        if not ObjectId.is_valid(document_id):
            return []
        query["_id"] = ObjectId(document_id)
    return [str(d["_id"]) for d in await documents.find(query, {"_id": 1}).to_list()]


async def entity_metadata(ids: list[str], published: list[str]) -> dict[str, dict]:
    if not ids or not published:
        return {}
    records = await rows(ENTITY_METADATA, ids=ids, published_ids=published)
    return {
        entity["id"]: {key: entity[key] for key in ("id", "name", "type", "aliases")}
        for record in records
        if (entity := entity_row(record)) is not None
    }


async def public_entities(found: list[dict], published: list[str]) -> list[dict]:
    entities = await entity_metadata([row["id"] for row in found], published)
    return [
        {
            **row,
            **{key: entities[row["id"]][key] for key in ("name", "type", "aliases") if key in row},
        }
        for row in found
        if row["id"] in entities
    ]


async def public_facts(found: list[dict], published: list[str]) -> list[dict]:
    ids = {fact[end]["id"] for fact in found for end in ("subject", "object") if fact[end]}
    entities = await entity_metadata(list(ids), published)
    return [
        {
            **fact,
            **{
                end: {key: entities[fact[end]["id"]][key] for key in ("id", "name", "type")}
                if fact[end]
                else None
                for end in ("subject", "object")
            },
        }
        for fact in found
        if all(not fact[end] or fact[end]["id"] in entities for end in ("subject", "object"))
    ]
