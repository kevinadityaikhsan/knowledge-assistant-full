"""Neo4j driver and the knowledge graph schema: constraints, vector and full-text indexes."""

from neo4j import AsyncGraphDatabase

from knowledge_assistant.settings import settings

driver = AsyncGraphDatabase.driver(
    settings.neo4j_uri,
    auth=(settings.neo4j_user, settings.neo4j_password),
    notifications_min_severity="WARNING",
)

VECTOR_OPTIONS = (
    "OPTIONS {indexConfig: {`vector.dimensions`: 768, `vector.similarity_function`: 'cosine'}}"
)

SCHEMA = [
    "CREATE CONSTRAINT document_id IF NOT EXISTS FOR (d:Document) REQUIRE d.id IS UNIQUE",
    "CREATE CONSTRAINT chunk_id IF NOT EXISTS FOR (c:Chunk) REQUIRE c.id IS UNIQUE",
    "CREATE CONSTRAINT entity_id IF NOT EXISTS FOR (e:Entity) REQUIRE e.id IS UNIQUE",
    "CREATE CONSTRAINT fact_id IF NOT EXISTS FOR (f:Fact) REQUIRE f.id IS UNIQUE",
    "CREATE INDEX chunk_document IF NOT EXISTS FOR (c:Chunk) ON (c.document_id)",
    "CREATE INDEX inactive_chunk_document IF NOT EXISTS FOR (c:InactiveChunk) ON (c.document_id)",
    "CREATE INDEX inactive_chunk_id IF NOT EXISTS FOR (c:InactiveChunk) ON (c.id)",
    "CREATE INDEX entity_space IF NOT EXISTS FOR (e:Entity) ON (e.space_id)",
    "CREATE INDEX fact_document IF NOT EXISTS FOR (f:Fact) ON (f.document_id)",
    "CREATE INDEX inactive_fact_document IF NOT EXISTS FOR (f:InactiveFact) ON (f.document_id)",
    "CYPHER 25 CREATE VECTOR INDEX chunk_embedding IF NOT EXISTS "
    f"FOR (c:Chunk) ON c.embedding WITH [c.space_id] {VECTOR_OPTIONS}",
    "CYPHER 25 CREATE VECTOR INDEX entity_embedding IF NOT EXISTS "
    f"FOR (e:Entity) ON e.embedding WITH [e.space_id] {VECTOR_OPTIONS}",
    "CYPHER 25 CREATE VECTOR INDEX fact_embedding IF NOT EXISTS "
    f"FOR (f:Fact) ON f.embedding WITH [f.space_id] {VECTOR_OPTIONS}",
    "CREATE FULLTEXT INDEX chunk_text IF NOT EXISTS FOR (c:Chunk) ON EACH [c.text]",
    "CREATE FULLTEXT INDEX entity_names IF NOT EXISTS "
    "FOR (e:Entity) ON EACH [e.name, e.alias_text]",
    "CREATE FULLTEXT INDEX fact_text IF NOT EXISTS FOR (f:Fact) ON EACH [f.statement, f.value]",
]


async def rows(cypher: str, **params: object) -> list[dict]:
    async with driver.session() as session:
        result = await session.run(cypher, params)
        return [record.data() async for record in result]


async def ensure_schema() -> None:
    async with driver.session() as session:
        for statement in SCHEMA:
            await session.run(statement)
