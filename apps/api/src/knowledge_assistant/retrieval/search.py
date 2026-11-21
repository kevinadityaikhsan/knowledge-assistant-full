"""Hybrid retrieval in the enabled spaces: chunk vectors, full-text, the facts closest to the
question, and the facts about the entities its keywords name. A chat about chosen documents
ranks their passages alone, by exact similarity, which is cheap for a handful of documents."""

import re

from bson import ObjectId

from knowledge_assistant import tracing
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.retrieval.fusion import reciprocal_rank_fusion

CANDIDATES = 20
ENTITIES = 10
MAX_SOURCES = 12

CHUNK_FIELDS = """c.id AS chunk_id, c.document_id AS document_id, c.filename AS filename,
c.page_start AS page_start, c.page_end AS page_end, c.section AS section, c.text AS text,
c.worksheet AS worksheet, c.cell_range AS cell_range, c.sheet_range AS sheet_range"""

VECTOR_QUERY = f"""CYPHER 25
MATCH (c:Chunk)
SEARCH c IN (VECTOR INDEX chunk_embedding FOR $vector WHERE c.space_id IN $space_ids LIMIT $k)
SCORE AS score
RETURN {CHUNK_FIELDS}
ORDER BY score DESC"""

SCOPED_VECTOR_QUERY = f"""MATCH (c:Chunk)
WHERE c.document_id IN $document_ids AND c.space_id IN $space_ids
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
WHERE c.document_id IN $document_ids AND c.space_id IN $space_ids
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

# Lucene queries are built from case-folded words, which hold no syntax characters and are never
# operators such as AND or NOT.
WORD = re.compile(r"\w+")


def lucene_text(text: str) -> str:
    """The words of `text` as optional terms; empty when it has none."""
    return " ".join(WORD.findall(text.casefold()))


def lucene_words(text: str) -> str:
    """Every word of `text` as a prefix or a close spelling, all of them required."""
    terms = []
    for word in WORD.findall(text.casefold()):
        terms.append(f"({word}* OR {word}~)" if len(word) > 3 else f"{word}*")
    return " AND ".join(terms)


async def rankings(
    question: str, keywords: list[str], space_ids: list[str], document_ids: list[str] | None = None
) -> dict[str, list]:
    """Each retrieval method's chunks, best first; the methods run concurrently."""
    vectors = await embed("query", [question, ", ".join(keywords)] if keywords else [question])
    params = {
        "space_ids": space_ids,
        "document_ids": document_ids,
        "k": CANDIDATES,
        # Full-text hits are filtered after the search, so a few documents need a wider net.
        "candidates": CANDIDATES * (25 if document_ids else 5),
    }
    vector_query = SCOPED_VECTOR_QUERY if document_ids else VECTOR_QUERY
    fact_query = SCOPED_FACT_QUERY if document_ids else FACT_QUERY
    queries = {"vector": rows(vector_query, vector=vectors[0], **params)}
    if text := lucene_text(question):
        queries["fulltext"] = rows(FULLTEXT_QUERY, text=text, **params)
    queries["facts"] = rows(fact_query, vector=vectors[0], **params)
    if keywords:
        queries["graph"] = rows(GRAPH_QUERY, vector=vectors[1], entities=ENTITIES, **params)
    return dict(zip(queries, await gather_calls(queries.values()), strict=True))


async def indexed(document_ids: set[str], space_ids: list[str]) -> set[str]:
    """Those of the documents that are indexed in the spaces."""
    query = {
        "_id": {"$in": [ObjectId(i) for i in document_ids]},
        "status": "indexed",
        "space_id": {"$in": space_ids},
    }
    return {str(d["_id"]) for d in await documents.find(query, {"_id": 1}).to_list()}


async def search(
    question: str, keywords: list[str], space_ids: list[str], document_ids: list[str] | None = None
) -> list[dict]:
    """Returns up to MAX_SOURCES chunks of indexed documents, best first. The graph can briefly
    hold a document that is not indexed, while it is being published or retired."""
    with tracing.retrieval_trace(question) as span:
        found = list((await rankings(question, keywords, space_ids, document_ids)).values())
        usable = await indexed(
            {row["document_id"] for ranking in found for row in ranking}, space_ids
        )
        chunks = fuse(
            [[row for row in ranking if row["document_id"] in usable] for ranking in found]
        )
        if span:
            span.set_outputs(chunks)
    return chunks


def fuse(rankings: list[list[dict]]) -> list[dict]:
    """Merges rankings with Reciprocal Rank Fusion and keeps the best MAX_SOURCES chunks."""
    chunks = {row["chunk_id"]: row for ranking in rankings for row in ranking}
    order = reciprocal_rank_fusion([[row["chunk_id"] for row in ranking] for ranking in rankings])
    return [chunks[chunk_id] for chunk_id in order[:MAX_SOURCES]]
