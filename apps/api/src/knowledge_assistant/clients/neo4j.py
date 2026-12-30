"""Neo4j driver and the knowledge graph schema: constraints, vector and full-text indexes."""

import re

from neo4j import AsyncGraphDatabase

from knowledge_assistant.settings import settings

driver = AsyncGraphDatabase.driver(
    settings.neo4j_uri,
    auth=(settings.neo4j_user, settings.neo4j_password),
    notifications_min_severity="WARNING",
)

# Matches an index returns before the filters that its own predicate can't state apply.
SEARCH_CANDIDATES = 200
# On a quantized index, Neo4j can fail a filtered search that finds fewer nodes than it asks for.
VECTOR_OPTIONS = (
    "OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine', "
    # A search weighs 30 times the nodes it returns, as fewer leave out some of the nearest.
    "`vector.quantization.enabled`: false, `vector.default_search_expansion_factor`: 30.0}}"
)

SCHEMA = [
    "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
    "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT fact_id IF NOT EXISTS FOR (f:Fact) REQUIRE f.id IS UNIQUE",
    "CREATE INDEX chunk_document IF NOT EXISTS FOR (c:Chunk) ON (c.document_id)",
    "CREATE INDEX chunk_table IF NOT EXISTS FOR (c:Chunk) ON (c.table)",
    "CREATE INDEX inactive_chunk_document IF NOT EXISTS FOR (c:InactiveChunk) ON (c.document_id)",
    "CREATE INDEX inactive_chunk_id IF NOT EXISTS FOR (c:InactiveChunk) ON (c.id)",
    "CREATE INDEX entity_space IF NOT EXISTS FOR (e:Entity) ON (e.space_id)",
    "CREATE INDEX fact_document IF NOT EXISTS FOR (f:Fact) ON (f.document_id)",
    "CREATE INDEX inactive_fact_document IF NOT EXISTS FOR (f:InactiveFact) ON (f.document_id)",
    (
        "CYPHER 25 CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS "
        f"FOR (c:Chunk) ON c.embedding WITH [c.space_id] {VECTOR_OPTIONS}"
    ),
    (
        "CYPHER 25 CREATE VECTOR INDEX entity_embedding IF NOT EXISTS "
        f"FOR (e:Entity) ON e.embedding WITH [e.space_id] {VECTOR_OPTIONS}"
    ),
    (
        "CYPHER 25 CREATE VECTOR INDEX fact_embedding IF NOT EXISTS "
        f"FOR (f:Fact) ON f.embedding WITH [f.space_id, f.document_id] {VECTOR_OPTIONS}"
    ),
    "CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (c:Chunk) ON EACH [c.text]",
    "CREATE FULLTEXT INDEX table_row_labels IF NOT EXISTS FOR (c:Chunk) ON EACH [c.row_labels]",
    (
        "CREATE FULLTEXT INDEX entity_names IF NOT EXISTS "
        "FOR (e:Entity) ON EACH [e.name, e.alias_text]"
    ),
    "CREATE FULLTEXT INDEX fact_text IF NOT EXISTS FOR (f:Fact) ON EACH [f.statement, f.value]",
]


def vector_score(cosine: float) -> float:
    """Neo4j's vector index score for a cosine similarity, which it reports as (1 + cosine) / 2."""
    return (1 + cosine) / 2


async def rows(cypher: str, **params: object) -> list[dict]:
    """The records of one query, which the driver repeats while Neo4j is briefly unavailable."""
    result = await driver.execute_query(cypher, params)
    return [record.data() for record in result.records]


async def ensure_schema() -> None:
    for statement in SCHEMA:
        await rows(statement)


# Lucene queries are built from case-folded words, which hold no syntax or operators.
WORD = re.compile(r"\w+")


def lucene_text(text: str) -> str:
    """The words of `text` as optional terms."""
    return " ".join(WORD.findall(text.casefold()))


def lucene_words(text: str) -> str:
    """Every word of `text` as a prefix or a close spelling, all of them required."""
    terms = []
    for word in WORD.findall(text.casefold()):
        terms.append(f"({word}* OR {word}~)" if len(word) > 3 else f"{word}*")
    return " AND ".join(terms)


def spellings(word: str) -> list[str]:
    """A case-folded word as written, then with as many slips of spelling as its length bears."""
    # One slip turns a short word into another word, and a number into another number.
    slips = 0 if len(word) < 3 or not word.isalpha() else 1 if len(word) < 6 else 2
    return [word, *(f"{word}~{n}" for n in range(1, slips + 1))]
