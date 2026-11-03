"""Hybrid retrieval in the enabled spaces: chunk vectors, full-text, the facts closest to the
question, and the facts about the entities its keywords name. A chat about chosen documents
ranks their passages alone, by exact similarity, which is cheap for a handful of documents."""

import re

from bson import ObjectId
from neo4j import AsyncSession

from knowledge_assistant.clients.embedding import embed_query
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import driver
from knowledge_assistant.retrieval.fusion import reciprocal_rank_fusion

CANDIDATES = 20
ENTITIES = 10
MAX_SOURCES = 12

CHUNK_FIELDS = """c.id AS chunk_id, c.document_id AS document_id, c.filename AS filename,
c.page_start AS page_start, c.page_end AS page_end, c.section AS section, c.text AS text"""

VECTOR_QUERY = f"""CYPHER 25
MATCH (c:Chunk)
SEARCH c IN (VECTOR INDEX chunk_embedding FOR $vector WHERE c.space_id IN $space_ids LIMIT $k)
SCORE AS score
RETURN {CHUNK_FIELDS}
ORDER BY score DESC"""

SCOPED_VECTOR_QUERY = f"""MATCH (c:Chunk)
WHERE c.document_id IN $document_ids
WITH c, vector.similarity.cosine(c.embedding, $vector) AS score
RETURN {CHUNK_FIELDS}
ORDER BY score DESC
LIMIT $k"""

FULLTEXT_QUERY = f"""CALL db.index.fulltext.queryNodes('chunk_text', $text, {{limit: $candidates}})
YIELD node AS c, score
WHERE c.space_id IN $space_ids AND ($document_ids IS NULL OR c.document_id IN $document_ids)
RETURN {CHUNK_FIELDS}
ORDER BY score DESC
LIMIT $k"""

FACT_QUERY = f"""CYPHER 25
MATCH (f:Fact)
SEARCH f IN (VECTOR INDEX fact_embedding FOR $vector WHERE f.space_id IN $space_ids LIMIT $k)
SCORE AS score
MATCH (c:Chunk)-[:STATES]->(f)
WITH c, max(score) AS best
RETURN {CHUNK_FIELDS}
ORDER BY best DESC"""

SCOPED_FACT_QUERY = f"""MATCH (c:Chunk)-[:STATES]->(f:Fact)
WHERE c.document_id IN $document_ids
WITH c, max(vector.similarity.cosine(f.embedding, $vector)) AS best
RETURN {CHUNK_FIELDS}
ORDER BY best DESC
LIMIT $k"""

GRAPH_QUERY = f"""CYPHER 25
MATCH (e:Entity)
SEARCH e IN (
  VECTOR INDEX entity_embedding FOR $vector WHERE e.space_id IN $space_ids LIMIT $entities
)
MATCH (c:Chunk)-[:STATES]->(:Fact)-[:SUBJECT|OBJECT]->(e)
WHERE $document_ids IS NULL OR c.document_id IN $document_ids
WITH c, count(DISTINCT e) AS entities
RETURN {CHUNK_FIELDS}
ORDER BY entities DESC
LIMIT $k"""

LUCENE_SPECIAL = re.compile(r'([+\-&|!(){}\[\]^"~*?:\\/])')
WORD = re.compile(r"\w+")


def lucene_escape(text: str) -> str:
    return LUCENE_SPECIAL.sub(r"\\\1", text)


def lucene_words(text: str) -> str:
    """Every word of `text` as a prefix or a close spelling, all of them required."""
    terms = []
    for word in WORD.findall(text.casefold()):
        escaped = lucene_escape(word)
        terms.append(f"({escaped}* OR {escaped}~)" if len(word) > 3 else f"{escaped}*")
    return " AND ".join(terms)


async def _rows(session: AsyncSession, cypher: str, **params: object) -> list[dict]:
    result = await session.run(cypher, params)
    return [record.data() async for record in result]


async def rankings(
    question: str, keywords: list[str], space_ids: list[str], document_ids: list[str] | None = None
) -> dict[str, list]:
    """Each retrieval method's chunks, best first."""
    vector = await embed_query(question)
    params = {
        "space_ids": space_ids,
        "document_ids": document_ids,
        "k": CANDIDATES,
        # Full-text hits are filtered after the search, so a few documents need a wider net.
        "candidates": CANDIDATES * (25 if document_ids else 5),
    }
    vector_query = SCOPED_VECTOR_QUERY if document_ids else VECTOR_QUERY
    fact_query = SCOPED_FACT_QUERY if document_ids else FACT_QUERY
    async with driver.session() as session:
        found = {
            "vector": await _rows(session, vector_query, vector=vector, **params),
            "fulltext": await _rows(
                session, FULLTEXT_QUERY, text=lucene_escape(question), **params
            ),
            "facts": await _rows(session, fact_query, vector=vector, **params),
        }
        if keywords:
            keyword_vector = await embed_query(", ".join(keywords))
            found["graph"] = await _rows(
                session, GRAPH_QUERY, vector=keyword_vector, entities=ENTITIES, **params
            )
    return found


async def indexed(document_ids: set[str]) -> set[str]:
    """Those of the documents that are indexed."""
    query = {"_id": {"$in": [ObjectId(i) for i in document_ids]}, "status": "indexed"}
    return {str(d["_id"]) for d in await documents.find(query, {"_id": 1}).to_list()}


async def search(
    question: str, keywords: list[str], space_ids: list[str], document_ids: list[str] | None = None
) -> list[dict]:
    """Returns up to MAX_SOURCES chunks of indexed documents, best first. The graph can briefly
    hold a document that is not indexed, while it is being published or retired."""
    found = list((await rankings(question, keywords, space_ids, document_ids)).values())
    usable = await indexed({row["document_id"] for ranking in found for row in ranking})
    return fuse([[row for row in ranking if row["document_id"] in usable] for ranking in found])


def fuse(rankings: list[list[dict]]) -> list[dict]:
    """Merges rankings with Reciprocal Rank Fusion and keeps the best MAX_SOURCES chunks."""
    chunks = {row["chunk_id"]: row for ranking in rankings for row in ranking}
    order = reciprocal_rank_fusion([[row["chunk_id"] for row in ranking] for ranking in rankings])
    return [chunks[chunk_id] for chunk_id in order[:MAX_SOURCES]]
