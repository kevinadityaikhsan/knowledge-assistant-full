"""Knowledge spaces with their overview, entity graph, entity search and entity facts."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from knowledge_assistant.auth.deps import AdminUser, CurrentUser, current_user
from knowledge_assistant.chatrooms.service import chat_language
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.mongo import chatrooms, documents, spaces
from knowledge_assistant.clients.neo4j import lucene_words, rows
from knowledge_assistant.shared.catalog import (
    CatalogCreate,
    CatalogUpdate,
    add_entry,
    edit_entry,
    remove_entry,
)
from knowledge_assistant.shared.errors import not_found
from knowledge_assistant.spaces.catalog import SpaceId, require_space, space_catalog
from knowledge_assistant.spaces.evidence import (
    ENDS,
    FACT_FIELDS,
    entity_metadata,
    public_entities,
    public_facts,
    published_ids,
)
from knowledge_assistant.spaces.questions import about_entity, starters

router = APIRouter(tags=["spaces"], dependencies=[Depends(current_user)])

NEIGHBOURS = 40
# Matches the indexes return before the space and document filters apply.
SEARCH_CANDIDATES = 200
SEARCH_LIMIT = 20
SHARED = 8
# Facts that make a useful "did you know": who decides, what is required, by when and how much.
NOTABLE = ["approves", "requires", "responsible_for", "has_deadline", "has_limit"]

# The graph shows active documents through their Chunk and Fact labels.
DEGREE = """COUNT { (e)<-[:SUBJECT|OBJECT]-(f:Fact)
                    WHERE f.document_id IN $published_ids }"""
MENTIONED = """EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e)
                        WHERE c.document_id IN $published_ids }"""
NODE_FIELDS = f"""e.id AS id, e.name AS name, e.type AS type, {DEGREE} AS degree,
COLLECT {{ MATCH (c:Chunk)-[:MENTIONS]->(e)
          WHERE c.document_id IN $published_ids RETURN DISTINCT c.document_id }} AS document_ids"""

OVERVIEW_QUERY = f"""MATCH (e:Entity {{space_id: $space_id}})
WHERE {MENTIONED}
RETURN {NODE_FIELDS}
ORDER BY degree DESC, name
LIMIT $limit"""

NEIGHBOURS_QUERY = """UNWIND $ids AS id
MATCH (:Entity {id: id})<-[:SUBJECT|OBJECT]-(f:Fact)-[:SUBJECT|OBJECT]->(n:Entity)
WHERE NOT n.id IN $ids AND f.document_id IN $published_ids
RETURN n.id AS id, count(DISTINCT f) AS facts
ORDER BY facts DESC
LIMIT $limit"""

NODES_QUERY = f"""UNWIND $ids AS id
MATCH (e:Entity {{id: id, space_id: $space_id}})
WHERE {MENTIONED}
RETURN {NODE_FIELDS}"""

EDGES_QUERY = """MATCH (s:Entity)<-[:SUBJECT]-(f:Fact)-[:OBJECT]->(o:Entity)
WHERE s.id IN $ids AND o.id IN $ids AND f.document_id IN $published_ids
RETURN s.id AS source, o.id AS target, collect(DISTINCT f.predicate) AS predicates,
       count(f) AS facts"""

DOCUMENT_NAMES_QUERY = """MATCH (c:Chunk)
WHERE c.document_id IN $ids AND c.document_id IN $published_ids
RETURN c.document_id AS id, min(c.filename) AS filename
ORDER BY filename"""

RELATED_DOCUMENTS_QUERY = """MATCH (c:Chunk {document_id: $document_id})-[:MENTIONS]->(e:Entity)
MATCH (other:Chunk)-[:MENTIONS]->(e)
WHERE other.document_id IN $published_ids AND other.document_id <> $document_id
RETURN other.document_id AS id, min(other.filename) AS filename,
       count(DISTINCT e) AS shared_entities
ORDER BY shared_entities DESC, filename"""

SEARCH_QUERY = """CALL db.index.fulltext.queryNodes('entity_names', $query, {limit: $candidates})
YIELD node AS e, score
WHERE e.space_id = $space_id AND EXISTS {
  MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases
ORDER BY score DESC
LIMIT $limit"""

NEAR_QUERY = """CYPHER 25
MATCH (e:Entity)
SEARCH e IN (
  VECTOR INDEX entity_embedding FOR $vector WHERE e.space_id = $space_id LIMIT $candidates
)
SCORE AS score
WHERE EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases
ORDER BY score DESC
LIMIT $limit"""

LIST_QUERY = """MATCH (e:Entity {space_id: $space_id})
WHERE EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases,
       COUNT { (e)<-[:SUBJECT|OBJECT]-(f:Fact)
               WHERE f.document_id IN $published_ids } AS degree
ORDER BY degree DESC, name
LIMIT $limit"""

FACTS_QUERY = f"""MATCH (:Entity {{id: $entity_id}})<-[:SUBJECT|OBJECT]-(f:Fact)
MATCH (c:Chunk)-[:STATES]->(f)
WHERE c.document_id IN $published_ids
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY predicate, filename, page"""

MENTIONS_QUERY = """MATCH (c:Chunk)-[m:MENTIONS]->(:Entity {id: $entity_id})
WHERE c.document_id IN $published_ids
RETURN c.document_id AS document_id, c.filename AS filename, c.page_start AS page,
       m.description AS description
ORDER BY filename, page"""

COUNTS_QUERY = """MATCH (c:Chunk {space_id: $space_id})
WHERE c.document_id IN $published_ids
WITH c.document_id AS id, sum(COUNT { (c)-[:STATES]->(:Fact) }) AS facts
RETURN id, facts,
       COUNT { MATCH (:Chunk {document_id: id})-[:MENTIONS]->(e:Entity) RETURN DISTINCT e }
         AS entities"""

ENTITY_COUNT_QUERY = """MATCH (e:Entity {space_id: $space_id})
WHERE EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN count(e) AS entities"""

SHARED_QUERY = """MATCH (e:Entity {space_id: $space_id})
WITH e, COLLECT { MATCH (c:Chunk)-[:MENTIONS]->(e)
                 WHERE c.document_id IN $published_ids
                 RETURN DISTINCT c.document_id } AS document_ids
WHERE size(document_ids) > 1
RETURN e.id AS id, e.name AS name, e.type AS type, document_ids,
       COUNT { (e)<-[:SUBJECT|OBJECT]-(f:Fact)
               WHERE f.document_id IN $published_ids } AS degree
ORDER BY degree DESC, name
LIMIT $limit"""

NOTABLE_QUERY = f"""MATCH (c:Chunk {{space_id: $space_id}})-[:STATES]->(f:Fact)
WHERE f.predicate IN $predicates AND (f.value IS NOT NULL OR f.condition IS NOT NULL)
  AND c.document_id IN $published_ids
  AND (size($document_ids) = 0 OR c.document_id IN $document_ids)
WITH c, f
ORDER BY rand()
LIMIT 1
{ENDS}
RETURN {FACT_FIELDS}"""


@router.get("/spaces")
async def list_spaces(_: CurrentUser) -> list[dict]:
    pipeline = [
        {"$match": {"status": "indexed"}},
        {"$group": {"_id": "$space_id", "count": {"$sum": 1}}},
    ]
    counts = {row["_id"]: row["count"] async for row in await documents.aggregate(pipeline)}
    return [
        {**meta, "indexed_documents": counts.get(space_id, 0)}
        for space_id, meta in (await space_catalog()).items()
    ]


@router.post("/spaces", status_code=201)
async def create_space(body: CatalogCreate, _: AdminUser) -> dict:
    return await add_entry(spaces, body)


@router.patch("/spaces/{space_id}")
async def update_space(space_id: SpaceId, body: CatalogUpdate, _: AdminUser) -> dict:
    return await edit_entry(spaces, space_id, body)


@router.delete("/spaces/{space_id}", status_code=204)
async def delete_space(space_id: SpaceId, _: AdminUser) -> None:
    """Deletes a space whose documents are all retired and that no open chat uses."""
    # shortcut: a concurrent upload or chat can still name the space, which a reservation stops.
    held = await documents.count_documents(
        {"space_id": space_id, "status": {"$nin": ["deleted", "rejected", "replaced"]}}, limit=1
    )
    chats = await chatrooms.count_documents({"space_ids": space_id, "deleted_at": None}, limit=1)
    reason = (
        "Delete the space's documents first."
        if held
        else "Chats still use this space."
        if chats
        else None
    )
    await remove_entry(spaces, space_id, reason)


async def _notable_fact(
    space_id: str, document_ids: list[str], published: list[str]
) -> dict | None:
    """A random notable fact, from `document_ids` when one of them has one."""
    params = {"space_id": space_id, "predicates": NOTABLE, "published_ids": published}
    found = await rows(NOTABLE_QUERY, document_ids=document_ids, **params)
    if not found and document_ids:
        found = await rows(NOTABLE_QUERY, document_ids=[], **params)
    facts = await public_facts(found, published)
    return facts[0] if facts else None


@router.get("/spaces/{space_id}/overview", dependencies=[Depends(require_space)])
async def space_overview(space_id: SpaceId, user: CurrentUser) -> dict:
    """A space's documents, shared entities, a notable fact and questions to start with."""
    language = await chat_language(user["_id"])
    active = (
        await documents.find(
            {"space_id": space_id, "status": "indexed"},
            {"filename": 1, "summary": 1, "language": 1},
        )
        .sort("filename", 1)
        .to_list()
    )
    published = [str(d["_id"]) for d in active]
    params = {"space_id": space_id, "published_ids": published}
    counts = {row["id"]: row for row in await rows(COUNTS_QUERY, **params)}
    in_language = [str(d["_id"]) for d in active if d.get("language") == language]
    entities = await rows(ENTITY_COUNT_QUERY, **params)
    items = [
        {
            "id": str(d["_id"]),
            "filename": d["filename"],
            "summary": d["summary"],
            "facts": counts.get(str(d["_id"]), {}).get("facts", 0),
            "entities": counts.get(str(d["_id"]), {}).get("entities", 0),
        }
        for d in active
    ]
    return {
        "language": language,
        "documents": items,
        "facts": sum(item["facts"] for item in items),
        "entities": entities[0]["entities"],
        "shared": await public_entities(
            await rows(SHARED_QUERY, limit=SHARED, **params), published
        ),
        "fact": await _notable_fact(space_id, in_language, published),
        "questions": await starters(space_id, language),
    }


@router.get("/spaces/{space_id}/graph", dependencies=[Depends(require_space)])
async def space_graph(
    space_id: SpaceId,
    _: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=300)] = 80,
    entity: Annotated[str | None, Query(max_length=40)] = None,
    depth: Annotated[int, Query(ge=1, le=2)] = 1,
    document_id: Annotated[str | None, Query(max_length=40)] = None,
) -> dict:
    """The most connected entities, or an entity with neighbours up to `depth` facts away."""
    published = await published_ids(space_id, document_id)
    params = {"space_id": space_id, "document_id": document_id, "published_ids": published}
    if entity is None:
        nodes = await rows(OVERVIEW_QUERY, limit=limit, **params)
    else:
        ids = [entity]
        for _ in range(depth):
            found = await rows(NEIGHBOURS_QUERY, ids=ids, limit=NEIGHBOURS, **params)
            ids += [row["id"] for row in found]
        nodes = await rows(NODES_QUERY, ids=ids, **params)
        if not any(node["id"] == entity for node in nodes):
            raise not_found()
    nodes = await public_entities(nodes, published)
    ids = [node["id"] for node in nodes]
    edges = await rows(EDGES_QUERY, ids=ids, published_ids=published)
    mentioned = {doc_id for node in nodes for doc_id in node["document_ids"]}
    shown = [document_id] if document_id else (list(mentioned) if entity else published)
    names = await rows(DOCUMENT_NAMES_QUERY, ids=shown, published_ids=published)
    related = []
    if document_id and published:
        related = await rows(
            RELATED_DOCUMENTS_QUERY,
            document_id=document_id,
            published_ids=await published_ids(space_id),
        )
    return {"nodes": nodes, "edges": edges, "documents": names, "related_documents": related}


@router.get("/spaces/{space_id}/entities", dependencies=[Depends(require_space)])
async def search_entities(
    space_id: SpaceId,
    _: CurrentUser,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    limit: Annotated[int, Query(ge=1, le=1000)] = 8,
) -> list[dict]:
    """Entities matching `q` by name, alias or meaning, or every entity, most connected first."""
    published = await published_ids(space_id)
    params = {"space_id": space_id, "published_ids": published}
    if q is None:
        found = await rows(LIST_QUERY, limit=limit, **params)
        return await public_entities(found, published)
    limit = min(limit, SEARCH_LIMIT)
    matches: dict[str, dict] = {}
    if query := lucene_words(q):
        hits = await rows(
            SEARCH_QUERY,
            query=query,
            **params,
            candidates=SEARCH_CANDIDATES,
            limit=limit,
        )
        matches = {row["id"]: {**row, "match": "name"} for row in hits}
    if len(matches) < limit:
        near = await rows(
            NEAR_QUERY,
            vector=await embed_query(q),
            candidates=SEARCH_CANDIDATES,
            limit=limit,
            **params,
        )
        for row in near:
            matches.setdefault(row["id"], {**row, "match": "meaning"})
    return await public_entities(list(matches.values())[:limit], published)


def _by_document(mentions: list[dict]) -> list[dict]:
    """The documents that mention an entity, with their pages and what each says about it."""
    by_document: dict[str, dict] = {}
    for mention in mentions:
        item = by_document.setdefault(
            mention["document_id"],
            {
                "document_id": mention["document_id"],
                "filename": mention["filename"],
                "pages": [],
                "descriptions": [],
            },
        )
        if mention["page"] not in item["pages"]:
            item["pages"].append(mention["page"])
        if mention["description"] and mention["description"] not in item["descriptions"]:
            item["descriptions"].append(mention["description"])
    return list(by_document.values())


@router.get("/spaces/{space_id}/entities/{entity_id}", dependencies=[Depends(require_space)])
async def space_entity(
    space_id: SpaceId,
    entity_id: str,
    user: CurrentUser,
    document_id: Annotated[str | None, Query(max_length=24)] = None,
) -> dict:
    """What the active documents, or only `document_id`, say about the entity."""
    published = await published_ids(space_id, document_id)
    entities = await entity_metadata([entity_id], published)
    if entity_id not in entities:
        raise not_found()
    entity = {**entities[entity_id], "space_id": space_id}
    params = {"entity_id": entity_id, "published_ids": published}
    language = await chat_language(user["_id"])
    return {
        **entity,
        "aliases": entity["aliases"] or [],
        "facts": await public_facts(await rows(FACTS_QUERY, **params), published),
        "documents": _by_document(await rows(MENTIONS_QUERY, **params)),
        "questions": await about_entity(space_id, entity_id, language, document_id),
    }
