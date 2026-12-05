"""Entities, facts and documents found by words or meaning, in one space or in every one."""

import asyncio
import re
from itertools import zip_longest

from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import lucene_words, rows
from knowledge_assistant.documents.service import visible_to
from knowledge_assistant.spaces.evidence import (
    ENDS,
    FACT_FIELDS,
    public_entities,
    public_facts,
    published_ids,
)

# Matches the indexes return before the space, document and relation filters apply.
SEARCH_CANDIDATES = 200
SEARCH_LIMIT = 20
# Facts close in meaning join the ones holding the words until a search has this many.
ENOUGH = 20
# What a search across the spaces shows of each kind.
SHOWN = {"documents": 5, "topics": 8, "facts": 8}

ENTITY_NAME_QUERY = """CALL db.index.fulltext.queryNodes(
  'entity_names', $query, {limit: $candidates})
YIELD node AS e, score
WHERE e.space_id = $space_id AND EXISTS {
  MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases
ORDER BY score DESC
LIMIT $limit"""

ENTITY_NEAR_QUERY = """CYPHER 25
MATCH (e:Entity)
SEARCH e IN (
  VECTOR INDEX entity_embedding FOR $vector WHERE e.space_id = $space_id LIMIT $candidates
)
SCORE AS score
WHERE EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.id AS id, e.name AS name, e.type AS type, e.aliases AS aliases
ORDER BY score DESC
LIMIT $limit"""

FACT_WORDS_QUERY = f"""CALL db.index.fulltext.queryNodes(
  'fact_text', $query, {{limit: $candidates}})
YIELD node AS f, score
MATCH (c:Chunk {{space_id: $space_id}})-[:STATES]->(f)
WHERE c.document_id IN $published_ids
  AND (size($predicates) = 0 OR f.predicate IN $predicates)
{ENDS}
RETURN {FACT_FIELDS}
ORDER BY score DESC
LIMIT $limit"""

FACT_NEAR_QUERY = f"""CYPHER 25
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


async def find_entities(space_id: str, q: str, limit: int, published: list[str]) -> list[dict]:
    """Entities named like `q`, then those closest in meaning."""
    params = {"space_id": space_id, "published_ids": published}
    limit = min(limit, SEARCH_LIMIT)
    matches: dict[str, dict] = {}
    if query := lucene_words(q):
        hits = await rows(
            ENTITY_NAME_QUERY,
            query=query,
            **params,
            candidates=SEARCH_CANDIDATES,
            limit=limit,
        )
        matches = {row["id"]: {**row, "match": "name"} for row in hits}
    if len(matches) < limit:
        near = await rows(
            ENTITY_NEAR_QUERY,
            vector=await embed_query(q),
            candidates=SEARCH_CANDIDATES,
            limit=limit,
            **params,
        )
        for row in near:
            matches.setdefault(row["id"], {**row, "match": "meaning"})
    return await public_entities(list(matches.values())[:limit], published)


async def search_facts(
    space_id: str, text: str, limit: int, published: list[str], predicates: list[str]
) -> list[dict]:
    """Facts holding the words of `text`, then those closest in meaning."""
    found: dict[str, dict] = {}
    params = {"space_id": space_id, "published_ids": published, "predicates": predicates}
    if query := lucene_words(text):
        hits = await rows(
            FACT_WORDS_QUERY, query=query, candidates=SEARCH_CANDIDATES, limit=limit, **params
        )
        found = {fact["id"]: {**fact, "match": "words"} for fact in hits}
    enough = min(limit, ENOUGH)
    if len(found) < enough:
        vector = await embed_query(text)
        near = await rows(
            FACT_NEAR_QUERY, vector=vector, candidates=SEARCH_CANDIDATES, limit=enough, **params
        )
        new = [fact for fact in near if fact["id"] not in found]
        found |= {fact["id"]: {**fact, "match": "meaning"} for fact in new[: enough - len(found)]}
    return await public_facts(list(found.values()), published)


def _alternate(lists: list[list[dict]], count: int) -> list[dict]:
    """Every space's matches of the words before those close in meaning, the spaces taking turns."""
    found = []
    for exact in (True, False):
        tier = [
            [item for item in items if (item["match"] != "meaning") == exact] for items in lists
        ]
        found += [item for row in zip_longest(*tier) for item in row if item is not None]
    return found[:count]


async def _documents(q: str, space_ids: list[str], user: dict) -> list[dict]:
    words = {"$regex": re.escape(q.strip()), "$options": "i"}
    query = {
        "status": "indexed",
        "space_id": {"$in": space_ids},
        "$and": [{"$or": [{"filename": words}, {"summary": words}]}, visible_to(user)],
    }
    fields = {"filename": 1, "summary": 1, "space_id": 1}
    found = await documents.find(query, fields).limit(SHOWN["documents"]).to_list()
    return [
        {
            "id": str(d["_id"]),
            "filename": d["filename"],
            "summary": d.get("summary"),
            "space_id": d["space_id"],
        }
        for d in found
    ]


async def _in_space(q: str, space_id: str) -> tuple[list[dict], list[dict]]:
    """The space's topics and facts matching `q`, each marked with the space."""
    published = await published_ids(space_id)
    if not published:
        return [], []
    topics, facts = await asyncio.gather(
        find_entities(space_id, q, SHOWN["topics"], published),
        search_facts(space_id, q, SHOWN["facts"], published, []),
    )
    mark = {"space_id": space_id}
    return [item | mark for item in topics], [item | mark for item in facts]


async def search(q: str, space_ids: list[str], user: dict) -> dict:
    """Documents, topics and facts matching `q` across the spaces, the best of each space first."""
    found, per_space = await asyncio.gather(
        _documents(q, space_ids, user), gather_calls(_in_space(q, space) for space in space_ids)
    )
    return {
        "documents": found,
        "topics": _alternate([topics for topics, _ in per_space], SHOWN["topics"]),
        "facts": _alternate([facts for _, facts in per_space], SHOWN["facts"]),
    }
