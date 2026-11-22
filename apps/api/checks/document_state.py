"""No-inference service checks using an isolated Mongo database and graph namespace.

Run in the API image with apps/api mounted at /verify and PYTHONPATH=/verify/src:
    python /verify/checks/document_state.py
"""

import asyncio
import copy
import os
import uuid
from collections.abc import AsyncIterator
from datetime import timedelta
from unittest.mock import AsyncMock, patch

from bson import ObjectId
from pymongo.errors import DuplicateKeyError

# Settings and clients load on import; select the isolated database and mock models first.
os.environ["MONGODB_DB"] = f"knowledge_check_{uuid.uuid4().hex}"
os.environ["LLM_MODE"] = "mock"

from knowledge_assistant.clients import mongo, neo4j, storage
from knowledge_assistant.documents import service
from knowledge_assistant.indexing import conflicts, pipeline
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.retrieval import search
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now
from knowledge_assistant.worker import handle_failure, maintain

CHECK_DB = os.environ["MONGODB_DB"]
assert mongo.db.name == CHECK_DB, "Service checks require a fresh process with isolated settings."
VECTOR = [1.0, *([0.0] * 767)]


async def vectors(kind: str, inputs: list[str], titles: list[str] | None = None) -> list[list]:
    return [VECTOR for _ in inputs]


def knowledge(document: dict, label: str) -> dict:
    entity_id = f"{CHECK_DB}_{label}"
    return {
        "entities": [{"id": entity_id, "name": label, "type": "concept"}],
        "mentions": [
            {
                "chunk_id": document["chunk_id"],
                "entity_id": entity_id,
                "name": label,
                "surface": label,
                "aliases": [],
                "type": "concept",
                "description": label,
            }
        ],
        "facts": [
            {
                "id": uuid.uuid4().hex,
                "chunk_id": document["chunk_id"],
                "subject": entity_id,
                "object": None,
                "predicate": "has_value",
                "value": label,
                "condition": None,
                "statement": label,
                "quote": label,
                "embedding": VECTOR,
            }
        ],
    }


async def fact_ids(document_id: ObjectId) -> list[str]:
    found = await neo4j.rows(
        "MATCH (f:Fact|InactiveFact {document_id: $id}) RETURN f.id AS id", id=str(document_id)
    )
    return sorted(row["id"] for row in found)


async def check_graph() -> None:
    document = {
        "_id": ObjectId(),
        "space_id": CHECK_DB,
        "filename": "Policy.pdf",
        "filename_key": "policy",
        "status": "indexed",
        "search_revision": 0,
        "chunk_id": uuid.uuid4().hex,
    }
    await mongo.documents.insert_one(document)
    chunk = {
        "id": document["chunk_id"],
        "text": "Old rule. New rule.",
        "page_start": 1,
        "page_end": 1,
        "section": None,
        "embedding": VECTOR,
    }
    old = knowledge(document, "Old rule")
    new = knowledge(document, "New rule")
    await graph_store.write_document(document, [chunk], old)

    await asyncio.gather(
        *(
            graph_store.set_searchable(str(document["_id"]), bool(revision % 2), revision)
            for revision in range(1, 7)
        )
    )
    state = (
        await neo4j.rows(
            "MATCH (d:Document {id: $id}) RETURN d.search_revision AS revision, "
            "EXISTS { MATCH (:Chunk)-[:PART_OF]->(d) } AS active",
            id=str(document["_id"]),
        )
    )[0]
    assert state == {"revision": 6, "active": False}, state

    original_write = graph_store._write_knowledge

    async def fail_after_write(tx, doc: dict, prepared: dict, active: bool) -> None:
        await original_write(tx, doc, prepared, active)
        raise RuntimeError("Fixture write failure")

    with patch.object(graph_store, "_write_knowledge", fail_after_write):
        try:
            await graph_store.replace_knowledge(document, new)
        except RuntimeError as error:
            assert str(error) == "Fixture write failure"
        else:
            raise AssertionError("The failed transaction unexpectedly committed")
    assert await fact_ids(document["_id"]) == [old["facts"][0]["id"]]

    await graph_store.replace_knowledge(document, new)
    assert await fact_ids(document["_id"]) == [new["facts"][0]["id"]]
    assert not await neo4j.rows(
        "MATCH (f:Fact {document_id: $id}) RETURN f", id=str(document["_id"])
    )
    assert await neo4j.rows("MATCH (c:InactiveChunk {id: $id}) RETURN c", id=document["chunk_id"])
    await mongo.documents.update_one(
        {"_id": document["_id"]},
        {"$set": {"search_revision": 7, "search_sync_pending": True}},
    )
    with (
        patch.object(service, "set_searchable", AsyncMock(side_effect=RuntimeError("Neo down"))),
        patch("knowledge_assistant.worker.logger.exception"),
    ):
        await maintain()
    assert (await mongo.documents.find_one({"_id": document["_id"]}))["search_sync_pending"]
    await maintain()
    assert "search_sync_pending" not in await mongo.documents.find_one({"_id": document["_id"]})
    assert await neo4j.rows("MATCH (f:Fact {document_id: $id}) RETURN f", id=str(document["_id"]))
    print("Graph rollback, inactive rebuild, ordered changes, and pending-sync recovery passed.")


async def check_versions() -> None:
    first = {
        "_id": ObjectId(),
        "space_id": CHECK_DB,
        "filename": "Version.pdf",
        "filename_key": "version",
        "status": "queued",
        "uploaded_by": service.WORKER,
        "processing": {"attempts": 1, "finished_at": None},
        "status_history": [],
    }
    second = {**copy.deepcopy(first), "_id": ObjectId()}
    await mongo.documents.insert_one(first)
    try:
        await mongo.documents.insert_one(second)
    except DuplicateKeyError as error:
        assert service.version_conflict(error)
    else:
        raise AssertionError("Two versions occupied the indexing slot")
    second["status"] = "pending_review"
    await mongo.documents.insert_one(second)
    try:
        await service.change_status(second, ("pending_review",), "queued", service.WORKER)
    except ApiError as error:
        assert error.code == "DOCUMENT_VERSION_IN_PROGRESS"
    else:
        raise AssertionError("Approval bypassed the occupied slot")
    await mongo.documents.update_one({"_id": first["_id"]}, {"$set": {"status": "indexed"}})
    await service.change_status(second, ("pending_review",), "processing", service.WORKER)
    second["status"] = "processing"
    try:
        await pipeline.index_document(second)
    except ApiError as error:
        assert error.code == "REPLACE_CONFIRMATION_REQUIRED"
        await handle_failure(second, error)
    else:
        raise AssertionError("Unconfirmed replacement started indexing")
    reviewed = await mongo.documents.find_one({"_id": second["_id"]})
    assert reviewed["status"] == "pending_review"
    assert reviewed["processing"]["attempts"] == 0
    print("Mongo version reservation and renewed replacement review passed.")


async def check_entity_cleanup() -> None:
    orphan, survivor, chunk = (f"{CHECK_DB}_{name}" for name in ("orphan", "survivor", "chunk"))
    await neo4j.rows(
        "CREATE (:Entity {id: $orphan, space_id: $space}), "
        "(e:Entity {id: $survivor, space_id: $space}), "
        "(c:Chunk {id: $chunk, document_id: $chunk, space_id: $space}) "
        "CREATE (c)-[:MENTIONS {name: 'Survivor', surface: 'Survivor', aliases: [], "
        "type: 'concept'}]->(e)",
        orphan=orphan,
        survivor=survivor,
        chunk=chunk,
        space=CHECK_DB,
    )
    entered, resume = asyncio.Event(), asyncio.Event()

    async def paused_vectors(*args: object) -> list[list[float]]:
        entered.set()
        await resume.wait()
        return [VECTOR]

    with patch.object(graph_store, "embed", paused_vectors):
        cleanup = asyncio.create_task(graph_store.refresh_entities([orphan, survivor]))
        await asyncio.wait_for(entered.wait(), 10)
        try:
            await neo4j.rows(
                "MATCH (c:Chunk {id: $chunk}), (e:Entity {id: $orphan}) "
                "CREATE (c)-[:MENTIONS]->(e) "
                "CREATE (f:Fact {space_id: $space})-[:SUBJECT]->(e)",
                chunk=chunk,
                orphan=orphan,
                space=CHECK_DB,
            )
        finally:
            resume.set()
        await cleanup
    linked = await neo4j.rows(
        "MATCH (e:Entity {id: $id}) RETURN COUNT { ()-[:MENTIONS]->(e) } AS mentions, "
        "COUNT { ()-[:SUBJECT]->(e) } AS facts",
        id=orphan,
    )
    assert linked == [{"mentions": 1, "facts": 1}], linked
    print("Concurrent entity cleanup preserves newly attached mentions and facts.")


async def check_entity_metadata() -> None:
    entity, first, second = (f"{CHECK_DB}_{name}" for name in ("metadata", "first", "second"))
    await neo4j.rows(
        "CREATE (e:Entity {id: $entity, space_id: $space}), "
        "(c:Chunk {space_id: $space, document_id: $first}) "
        "CREATE (c)-[:MENTIONS {name: 'Role', surface: 'Role', aliases: [], type: 'role'}]->(e)",
        entity=entity,
        first=first,
        space=CHECK_DB,
    )
    entered, resume = asyncio.Event(), asyncio.Event()

    async def paused_vectors(*_: object) -> list[list[float]]:
        entered.set()
        await resume.wait()
        return [VECTOR]

    with patch.object(graph_store, "embed", paused_vectors):
        pending = asyncio.create_task(graph_store.refresh_entities([entity]))
        await asyncio.wait_for(entered.wait(), 10)
        try:
            await neo4j.rows(
                "MATCH (e:Entity {id: $entity}) "
                "CREATE (c:Chunk {space_id: $space, document_id: $second}) "
                "CREATE (c)-[:MENTIONS {name: 'Role', surface: 'New alias', "
                "aliases: ['New alias'], type: 'role'}]->(e)",
                entity=entity,
                second=second,
                space=CHECK_DB,
            )
            with patch.object(graph_store, "embed", vectors):
                await graph_store.refresh_entities([entity])
        finally:
            resume.set()
        try:
            await pending
        except RuntimeError as error:
            assert "mentions changed" in str(error)
        else:
            raise AssertionError("Stale entity metadata was accepted")
    current = (
        await neo4j.rows(
            "MATCH (e:Entity {id: $id}) RETURN e.document_ids AS documents, e.aliases AS aliases",
            id=entity,
        )
    )[0]
    assert set(current["documents"]) == {first, second}
    assert "New alias" in current["aliases"]
    print("Stale metadata snapshots cannot overwrite newer entity contributions.")


async def check_upload_reservations() -> None:
    expired, completed = ObjectId(), ObjectId()
    await mongo.documents.insert_many(
        [
            {
                "_id": expired,
                "status": "uploading",
                "upload_started_at": now() - timedelta(hours=2),
                "space_id": CHECK_DB,
                "filename_key": "expired",
                "status_history": [],
            },
            {
                "_id": completed,
                "status": "uploading",
                "upload_started_at": now(),
                "space_id": CHECK_DB,
                "filename_key": "completed",
                "status_history": [],
            },
        ]
    )
    published = await service.finish_upload({"_id": completed, "status": "queued"})
    assert published["status"] == "queued"

    async def candidates(_: object) -> AsyncIterator[list[str]]:
        yield [str(expired), str(completed)]

    deleted = AsyncMock()
    with (
        patch.object(storage, "artifact_ids_before", candidates),
        patch.object(storage, "delete_artifacts", deleted),
    ):
        await service.clean_orphaned_uploads()
    deleted.assert_awaited_once_with(str(expired))
    try:
        await service.finish_upload({"_id": expired, "status": "queued"})
    except ApiError as error:
        assert error.code == "INVALID_STATE"
    else:
        raise AssertionError("An expired reservation published after storage cleanup")
    assert (await mongo.documents.find_one({"_id": completed}))["status"] == "queued"
    print("Upload reservation expiry fences publication and preserves committed sources.")


async def check_failure_cleanup() -> None:
    document = {
        "_id": ObjectId(),
        "space_id": CHECK_DB,
        "filename": "Failed.pdf",
        "filename_key": "failed",
        "status": "processing",
        "processing": {"attempts": 3},
        "status_history": [],
        "chunk_id": uuid.uuid4().hex,
    }
    await mongo.documents.insert_one(document)
    chunk = {
        "id": document["chunk_id"],
        "seq": 0,
        "text": "Stale rule.",
        "page_start": 1,
        "page_end": 1,
        "section": None,
        "embedding": VECTOR,
    }
    prepared = knowledge(document, "Stale rule")
    await graph_store.write_document(document, [chunk], prepared, active=False)
    with (
        patch.object(service, "remove_document", AsyncMock(side_effect=RuntimeError("Neo down"))),
        patch("knowledge_assistant.worker.logger.exception"),
    ):
        await handle_failure(document, RuntimeError("Extraction failed"))
    stored = await mongo.documents.find_one({"_id": document["_id"]})
    assert stored["status"] == "failed" and stored["graph_cleanup_pending"], stored
    await maintain()
    assert "graph_cleanup_pending" not in await mongo.documents.find_one({"_id": document["_id"]})
    left = await neo4j.rows(
        "MATCH (n:Chunk|InactiveChunk|Fact|InactiveFact {document_id: $id}) RETURN n",
        id=str(document["_id"]),
    )
    assert not left and not await neo4j.rows(
        "MATCH (e:Entity {id: $id}) RETURN e", id=prepared["entities"][0]["id"]
    )
    print("A failed indexing attempt's graph data is removed, also after a failed first try.")


async def check_chunk_order() -> None:
    document = {"_id": ObjectId(), "space_id": CHECK_DB, "filename": "Order.pdf"}
    await mongo.documents.insert_one(document)
    chunks = [
        {
            "id": uuid.uuid4().hex,
            "seq": n,
            "text": f"Part {n}",
            "page_start": 1,
            "page_end": 1,
            "section": None,
            "embedding": VECTOR,
        }
        for n in range(6)
    ]
    empty = {"entities": [], "mentions": [], "facts": []}
    await graph_store.write_document(document, chunks[::-1], empty)
    stored = await graph_store.document_chunks(str(document["_id"]))
    assert [c["text"] for c in stored] == [f"Part {n}" for n in range(6)], stored
    scoped = {"vector": VECTOR, "document_ids": [str(document["_id"])], "k": 3}
    assert not await neo4j.rows(search.SCOPED_VECTOR_QUERY, space_ids=["elsewhere"], **scoped)
    assert len(await neo4j.rows(search.SCOPED_VECTOR_QUERY, space_ids=[CHECK_DB], **scoped)) == 3
    print("Chunks keep their order within a page, and scoped search stays in the chat's spaces.")


async def check_entity_drop_waits_for_new_mentions() -> None:
    entity, chunk = f"{CHECK_DB}_late", f"{CHECK_DB}_late_chunk"
    await neo4j.rows(
        "CREATE (:Entity {id: $entity, space_id: $space}), "
        "(:Chunk {id: $chunk, document_id: $chunk, space_id: $space})",
        entity=entity,
        chunk=chunk,
        space=CHECK_DB,
    )
    mention = {
        "chunk_id": chunk,
        "entity_id": entity,
        "name": "Late",
        "surface": "Late",
        "aliases": [],
        "type": "concept",
        "description": "Late",
    }
    # The writer's statements: entities are locked before mentions are added.
    async with neo4j.driver.session() as session:
        tx = await session.begin_transaction()
        await tx.run(
            graph_store.WRITE_ENTITIES,
            entities=[{"id": entity, "name": "Late", "type": "concept"}],
            space_id=CHECK_DB,
        )
        await tx.run(graph_store.WRITE_MENTIONS.format(chunk="Chunk"), mentions=[mention])
        dropping = asyncio.create_task(neo4j.rows(graph_store.DROP_ENTITIES, ids=[entity]))
        await asyncio.sleep(0.5)
        await tx.commit()
    await asyncio.wait_for(dropping, 10)
    assert await neo4j.rows("MATCH (e:Entity {id: $id}) RETURN e", id=entity)
    print("Dropping an unmentioned entity waits for a mention that is being written.")


async def check_conflict_queries() -> None:
    first, second = f"{CHECK_DB}_a", f"{CHECK_DB}_b"
    await neo4j.rows(
        "CREATE (s:Entity {id: $first + '_s', space_id: $space, name: 'Claim'}), "
        "(o:Entity {id: $first + '_o', space_id: $space, name: 'Manager'}) "
        "WITH s, o UNWIND [[$first, 'Limit is 1.'], [$second, 'Limit is 2.']] AS side "
        "CREATE (c:Chunk {id: side[0], document_id: side[0], space_id: $space, page_start: 1, "
        "filename: side[0]})-[:STATES]->(f:Fact {id: side[0] + '_f', document_id: side[0], "
        "space_id: $space, predicate: 'has_limit', statement: side[1], quote: side[1]}), "
        "(f)-[:SUBJECT]->(s), (f)-[:OBJECT]->(o)",
        first=first,
        second=second,
        space=CHECK_DB,
    )
    pairs = await neo4j.rows(
        conflicts.CANDIDATES,
        space_id=CHECK_DB,
        document_id=None,
        exclude=[],
        rules=conflicts.RULES,
        limit=10,
    )
    assert len(pairs) == 1, pairs
    sides = [
        {"key": "kept", "document_id": first, "statement": "Limit is 1."},
        {"key": "reworded", "document_id": first, "statement": "The limit is 1."},
    ]
    stated = {row["key"]: row["stated"] for row in await neo4j.rows(conflicts.STATED, sides=sides)}
    assert stated == {"kept": True, "reworded": False}, stated
    print("Conflict pairs come once per statement pair, and reworded statements are detected.")


async def main() -> None:
    try:
        await mongo.ensure_indexes()
        await neo4j.ensure_schema()
        with patch.object(graph_store, "embed", vectors):
            await check_graph()
        await check_versions()
        await check_entity_cleanup()
        await check_entity_metadata()
        await check_upload_reservations()
        with patch.object(graph_store, "embed", vectors):
            await check_failure_cleanup()
            await check_chunk_order()
        await check_entity_drop_waits_for_new_mentions()
        await check_conflict_queries()
    finally:
        assert CHECK_DB.startswith("knowledge_check_") and len(CHECK_DB) == 48
        await neo4j.rows("MATCH (n {space_id: $space}) DETACH DELETE n", space=CHECK_DB)
        await mongo.client.drop_database(CHECK_DB)
        await mongo.client.close()
        await neo4j.driver.close()


if __name__ == "__main__":
    asyncio.run(main())
