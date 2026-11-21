"""Facts of a space: by relation for the rule tables, by text for search, and the chains of facts
that connect two entities."""

from typing import Annotated

from fastapi import APIRouter, Depends, Query

from knowledge_assistant.auth.deps import CurrentUser, current_user
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.indexing.extract import Predicate
from knowledge_assistant.retrieval.search import lucene_words
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.spaces.catalog import SpaceId, require_space
from knowledge_assistant.spaces.evidence import entity_metadata, public_facts, published_ids

router = APIRouter(tags=["spaces"], dependencies=[Depends(current_user)])

SEARCH_CANDIDATES = 50
MAX_PATHS = 5
# Six facts: a chain longer than that rarely says anything about how two things relate.
MAX_HOPS = 12

FACT_FIELDS = """f.id AS id, f.predicate AS predicate, f.value AS value, f.condition AS condition,
f.statement AS statement, f.quote AS quote, c.document_id AS document_id,
c.filename AS filename, c.page_start AS page, s {.id, .name, .type} AS subject,
o {.id, .name, .type} AS object"""

ENDS = """MATCH (f)-[:SUBJECT]->(s:Entity)
OPTIONAL MATCH (f)-[:OBJECT]->(o:Entity)"""

LIST_QUERY = f"""MATCH (c:Chunk {{space_id: $space_id}})-[:STATES]->(f:Fact)
WHERE (size($predicates) = 0 OR f.predicate IN $predicates)
  AND c.document_id IN $published_ids
  AND ($document_id IS NULL OR c.document_id = $document_id)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY s.name, f.predicate, filename, page
LIMIT $limit"""

TEXT_QUERY = f"""CALL db.index.fulltext.queryNodes('fact_text', $query, {{limit: $candidates}})
YIELD node AS f, score
MATCH (c:Chunk {{space_id: $space_id}})-[:STATES]->(f)
WHERE c.document_id IN $published_ids
  AND (size($predicates) = 0 OR f.predicate IN $predicates)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY score DESC
LIMIT $limit"""

NEAR_QUERY = f"""CYPHER 25
MATCH (f:Fact)
SEARCH f IN (VECTOR INDEX fact_embedding FOR $vector WHERE f.space_id = $space_id LIMIT $limit)
SCORE AS score
MATCH (c:Chunk)-[:STATES]->(f)
WHERE c.document_id IN $published_ids
  AND (size($predicates) = 0 OR f.predicate IN $predicates)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY score DESC"""

# Facts link entities, so a path alternates entity, fact, entity. Inactive facts lack the Fact
# label, so paths run through active documents only, or through one document's facts.
PATHS_QUERY = f"""CYPHER 25
MATCH (a:Entity {{id: $source, space_id: $space_id}})
MATCH (b:Entity {{id: $target, space_id: $space_id}})
MATCH p = ALL SHORTEST (a) ((x)-[:SUBJECT|OBJECT]-(y:Entity|Fact
  WHERE y:Entity OR y.document_id IN $published_ids)){{1,{MAX_HOPS}}} (b)
RETURN [n IN nodes(p) WHERE n:Entity | n.id] AS entities,
       [n IN nodes(p) WHERE n:Fact | n.id] AS facts
LIMIT $limit"""

BY_ID_QUERY = f"""MATCH (c:Chunk)-[:STATES]->(f:Fact)
WHERE f.id IN $ids AND c.document_id IN $published_ids
{ENDS}
RETURN {FACT_FIELDS}"""


async def search_facts(
    space_id: str, text: str, limit: int, published: list[str], predicates: list[str]
) -> list[dict]:
    """Facts whose statement or value holds the words of `text`, then those closest in meaning;
    with `predicates`, those relations alone."""
    found: dict[str, dict] = {}
    params = {"space_id": space_id, "published_ids": published, "predicates": predicates}
    if query := lucene_words(text):
        hits = await rows(
            TEXT_QUERY, query=query, candidates=SEARCH_CANDIDATES, limit=limit, **params
        )
        found = {fact["id"]: fact for fact in hits}
    if len(found) < limit:
        vector = await embed_query(text)
        for fact in await rows(NEAR_QUERY, vector=vector, limit=limit, **params):
            found.setdefault(fact["id"], fact)
    return await public_facts(list(found.values())[:limit], published)


@router.get("/spaces/{space_id}/facts", dependencies=[Depends(require_space)])
async def list_facts(
    space_id: SpaceId,
    _: CurrentUser,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    predicate: Annotated[list[Predicate] | None, Query()] = None,
    document_id: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
) -> list[dict]:
    """Facts by text when `q` is given, otherwise every fact, filtered by relation and document."""
    published = await published_ids(space_id, document_id)
    if q is not None:
        return await search_facts(space_id, q, min(limit, 20), published, predicate or [])
    found = await rows(
        LIST_QUERY,
        space_id=space_id,
        predicates=predicate or [],
        document_id=document_id,
        published_ids=published,
        limit=limit,
    )
    return await public_facts(found, published)


def assemble(found: list[dict], facts: dict[str, dict], entities: dict[str, dict]) -> list[dict]:
    """Each path as its entities in order and the fact that links each pair of neighbours."""
    return [
        {
            "entities": [entities[entity_id] for entity_id in path["entities"]],
            "facts": [facts[fact_id] for fact_id in path["facts"]],
        }
        for path in found
        if all(entity_id in entities for entity_id in path["entities"])
        and all(fact_id in facts for fact_id in path["facts"])
    ]


@router.get("/spaces/{space_id}/paths", dependencies=[Depends(require_space)])
async def find_paths(
    space_id: SpaceId,
    _: CurrentUser,
    source: Annotated[str, Query(max_length=40)],
    target: Annotated[str, Query(max_length=40)],
    document_id: Annotated[str | None, Query(max_length=24)] = None,
) -> dict:
    """The shortest chains of facts between two entities, up to MAX_PATHS of them; with
    `document_id`, through that document's facts alone."""
    if source == target:
        raise ApiError(422, "SAME_ENTITY", "Pick two different entities.")
    published = await published_ids(space_id, document_id)
    ends = await entity_metadata([source, target], published)
    if len(ends) < 2:
        raise not_found()
    found = await rows(
        PATHS_QUERY,
        source=source,
        target=target,
        space_id=space_id,
        document_id=document_id,
        published_ids=published,
        limit=MAX_PATHS,
    )
    fact_ids = list({fact_id for path in found for fact_id in path["facts"]})
    entity_ids = list({entity_id for path in found for entity_id in path["entities"]})
    shown = await rows(BY_ID_QUERY, ids=fact_ids, published_ids=published)
    facts = {fact["id"]: fact for fact in await public_facts(shown, published)}
    entities = {
        entity_id: {key: entity[key] for key in ("id", "name", "type")}
        for entity_id, entity in (await entity_metadata(entity_ids, published)).items()
    }
    return {
        "source": {key: ends[source][key] for key in ("id", "name", "type")},
        "target": {key: ends[target][key] for key in ("id", "name", "type")},
        "paths": assemble(found, facts, entities),
    }
