"""A space's facts by relation, by text, and as chains connecting two entities."""

from typing import Annotated, get_args

from fastapi import APIRouter, Depends, Query

from knowledge_assistant.auth.deps import CurrentUser, current_user
from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.neo4j import lucene_words, rows
from knowledge_assistant.knowledge.vocabulary import Predicate
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.spaces.catalog import SpaceId, require_space
from knowledge_assistant.spaces.evidence import (
    ENDS,
    FACT_FIELDS,
    entity_metadata,
    public_facts,
    published_ids,
)

router = APIRouter(tags=["spaces"], dependencies=[Depends(current_user)])

# Matches the indexes return before the space, document and relation filters apply.
SEARCH_CANDIDATES = 200
# Facts close in meaning join the ones holding the words until a search has this many.
ENOUGH = 20
MAX_PATHS = 5
# Six facts: a chain longer than that rarely says anything about how two things relate.
MAX_HOPS = 12


LIST_QUERY = f"""MATCH (c:Chunk {{space_id: $space_id}})-[:STATES]->(f:Fact)
WHERE (size($predicates) = 0 OR f.predicate IN $predicates)
  AND c.document_id IN $published_ids
  AND ($document_id IS NULL OR c.document_id = $document_id)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY COUNT {{ (s)<-[:SUBJECT]-(:Fact) }} DESC, s.name,
  [n IN range(0, size($order) - 1) WHERE $order[n] = f.predicate], filename, page, f.id
SKIP $skip
LIMIT $limit"""

COUNTS_QUERY = """MATCH (c:Chunk {space_id: $space_id})-[:STATES]->(f:Fact)
WHERE c.document_id IN $published_ids
RETURN f.predicate AS predicate, count(*) AS facts"""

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
SEARCH f IN (
  VECTOR INDEX fact_embedding FOR $vector WHERE f.space_id = $space_id LIMIT $candidates
)
SCORE AS score
MATCH (c:Chunk)-[:STATES]->(f)
WHERE c.document_id IN $published_ids
  AND (size($predicates) = 0 OR f.predicate IN $predicates)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY score DESC
LIMIT $limit"""

# A path alternates entity and fact, through Fact-labelled facts of active documents only.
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
    """Facts holding the words of `text`, then those closest in meaning."""
    found: dict[str, dict] = {}
    params = {"space_id": space_id, "published_ids": published, "predicates": predicates}
    if query := lucene_words(text):
        hits = await rows(
            TEXT_QUERY, query=query, candidates=SEARCH_CANDIDATES, limit=limit, **params
        )
        found = {fact["id"]: fact for fact in hits}
    enough = min(limit, ENOUGH)
    if len(found) < enough:
        vector = await embed_query(text)
        near = await rows(
            NEAR_QUERY, vector=vector, candidates=SEARCH_CANDIDATES, limit=enough, **params
        )
        new = [fact for fact in near if fact["id"] not in found]
        found |= {fact["id"]: fact for fact in new[: enough - len(found)]}
    return await public_facts(list(found.values()), published)


@router.get("/spaces/{space_id}/facts", dependencies=[Depends(require_space)])
async def list_facts(
    space_id: SpaceId,
    _: CurrentUser,
    q: Annotated[str | None, Query(min_length=1, max_length=100)] = None,
    predicate: Annotated[list[Predicate] | None, Query()] = None,
    document_id: Annotated[str | None, Query(max_length=40)] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 200,
    skip: Annotated[int, Query(ge=0)] = 0,
) -> list[dict]:
    """Facts by text when `q` is given, otherwise by subject, the one with the most facts first."""
    published = await published_ids(space_id, document_id)
    if q is not None:
        return await search_facts(space_id, q, min(limit, 100), published, predicate or [])
    found = await rows(
        LIST_QUERY,
        space_id=space_id,
        predicates=predicate or [],
        document_id=document_id,
        published_ids=published,
        limit=limit,
        skip=skip,
        order=get_args(Predicate),
    )
    return await public_facts(found, published)


@router.get("/spaces/{space_id}/facts/counts", dependencies=[Depends(require_space)])
async def count_facts(
    space_id: SpaceId,
    _: CurrentUser,
    document_id: Annotated[str | None, Query(max_length=40)] = None,
) -> dict[str, int]:
    """How many facts the space, or one of its documents, states under each relation."""
    published = await published_ids(space_id, document_id)
    found = await rows(COUNTS_QUERY, space_id=space_id, published_ids=published)
    return {row["predicate"]: row["facts"] for row in found}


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
    """The shortest chains of facts between two entities, up to MAX_PATHS of them."""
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
