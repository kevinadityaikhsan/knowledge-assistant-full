"""Public graph metadata derived only from the documents eligible for active search."""

import json

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents, spaces
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.knowledge.graph_store import entity_row
from knowledge_assistant.knowledge.identity import identity_key
from knowledge_assistant.knowledge.kinds import kind_joins

ENTITY_METADATA = """UNWIND $ids AS id
MATCH (e:Entity {id: id})<-[m:MENTIONS]-(c:Chunk)
WHERE c.document_id IN $published_ids
RETURN e.id AS id, e.space_id AS space_id,
       collect(m {.name, .surface, .aliases, .type, .kind}) AS mentions,
       collect(DISTINCT c.document_id) AS documents"""
CITED_ENTITIES = """MATCH (c:Chunk)-[:MENTIONS]->(e:Entity)
WHERE c.id IN $ids AND c.document_id IN $published_ids
RETURN e.id AS id, count(DISTINCT c) AS passages
ORDER BY passages DESC, id"""

FACT_FIELDS = """f.id AS id, f.force AS force, f.action AS action, f.value AS value,
f.constraints AS constraints, f.statement AS statement, f.quotes AS quotes, f.titles AS titles,
c.document_id AS document_id, c.filename AS filename, c.page_start AS page,
c.worksheet AS worksheet, s {.id, .name, .type} AS subject, o {.id, .name, .type} AS object,
b {.id, .name, .type} AS based_on"""

# A fact's ends: the entity it is about, the one its action is on, and what sets it.
ENDS_OF = ("subject", "object", "based_on")


ENDS = """MATCH (f)-[:SUBJECT]->(s:Entity)
OPTIONAL MATCH (f)-[:OBJECT]->(o:Entity)
OPTIONAL MATCH (f)-[:BASED_ON]->(b:Entity)"""


async def owner_kind_names(space_id: str) -> dict[str, str]:
    """The names a space's owner gives its kinds, by the kind's identity key."""
    found = await spaces.find_one({"_id": space_id}, {"kind_names": 1})
    return (found or {}).get("kind_names") or {}


async def kind_names(space_id: str) -> dict[str, str]:
    """The name each kind is shown by: the kind it joins, as the space's owner names that kind."""
    owner = await owner_kind_names(space_id)
    joins = await kind_joins(space_id)
    return {key: owner.get(identity_key(label), label) for key, label in joins.items()} | owner


def shown(kind: str | None, names: dict[str, str]) -> str | None:
    """A kind as the space's owner names it, or as its documents do."""
    return names.get(identity_key(kind), kind) if kind else None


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
    # A space's owner may rename its kinds, which every reader shows.
    names = {space: await kind_names(space) for space in {r["space_id"] for r in records}}
    return {
        entity["id"]: {key: entity[key] for key in ("id", "name", "type", "aliases")}
        | {"space_id": record["space_id"], "kind": shown(entity["kind"], names[record["space_id"]])}
        for record in records
        if (entity := entity_row(record)) is not None
    }


async def cited_entities(citations: list[dict]) -> list[dict]:
    """The entities the cited passages name as topics to explore, those named in most first."""
    cited = {
        c["document_id"]
        for c in citations
        if c.get("chunk_id") and ObjectId.is_valid(c["document_id"])
    }
    if not cited:
        return []
    query = {"_id": {"$in": [ObjectId(i) for i in cited]}, "status": "indexed"}
    published = [str(d["_id"]) for d in await documents.find(query, {"_id": 1}).to_list()]
    ids = [c["chunk_id"] for c in citations if c.get("chunk_id")]
    found = await rows(CITED_ENTITIES, ids=ids, published_ids=published) if published else []
    if not found:
        return []
    entities = await entity_metadata([row["id"] for row in found], published)
    named = [entities[row["id"]] for row in found if row["id"] in entities]
    return [{key: entity[key] for key in ("id", "space_id", "name", "type")} for entity in named]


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
    ids = {fact[end]["id"] for fact in found for end in ENDS_OF if fact[end]}
    entities = await entity_metadata(list(ids), published)
    return [
        {
            **fact,
            "quotes": json.loads(fact["quotes"]),
            "constraints": json.loads(fact["constraints"]),
            **{
                end: {key: entities[fact[end]["id"]][key] for key in ("id", "name", "type")}
                if fact[end]
                else None
                for end in ENDS_OF
            },
        }
        for fact in found
        if all(not fact[end] or fact[end]["id"] in entities for end in ENDS_OF)
    ]
