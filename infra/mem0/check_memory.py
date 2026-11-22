"""Check shared embeddings and Mem0 hybrid CRUD against isolated Qdrant records."""

import asyncio
import os
import tempfile
import uuid
from unittest.mock import AsyncMock, patch

os.environ["MEM0_TELEMETRY"] = "false"
os.environ["MEM0_DIR"] = tempfile.mkdtemp(prefix="knowledge-memory-")
os.environ["MEMORY_DIRECTORY"] = os.environ["MEM0_DIR"]
os.environ["MEMORY_COLLECTION"] = f"check_{uuid.uuid4().hex}"
os.environ["LLM_MODE"] = "mock"

from knowledge_assistant.personal_memory.engine import MemoryEngine
from knowledge_assistant.personal_memory.runtime import PersonalMemory, personal_memory
from knowledge_assistant.shared.errors import ApiError
from server import delete_entity, delete_user_memories


async def check_admin_deletion() -> None:
    owner_id = "000000000000000000000001"
    with patch.object(personal_memory, "forget", new_callable=AsyncMock) as forget:
        await delete_user_memories(owner_id, None)
        await delete_entity("user", owner_id, None)
        assert forget.await_count == 2
        forget.assert_awaited_with(owner_id)
        try:
            await delete_user_memories("invalid", None)
        except ApiError as error:
            assert error.status == 404
        else:
            raise AssertionError("Invalid memory owner accepted")


def main() -> None:
    asyncio.run(check_admin_deletion())
    engine = MemoryEngine()
    memory = PersonalMemory()
    memory.engine = engine
    try:
        tracker = engine.begin()
        inserted = engine.remember(
            "The user prefers concise answers.", "alice", "source_a", "room_a", True
        )
        assert inserted and tracker.input_tokens > 0
        engine.remember("The user prefers tables for project NUSA42.", "bob", "b", "room_b", False)
        assert engine.search("concise answers", filters={"user_id": "alice"})["results"]
        assert not engine.search("concise answers", filters={"user_id": "nobody"})["results"]
        assert engine.vector_store.keyword_search("NUSA42", filters={"user_id": "bob"})
        records = engine.get_all(filters={"user_id": "alice"})["results"]
        engine.update(records[0]["id"], "The user prefers detailed answers.")
        assert "detailed" in engine.get(records[0]["id"])["memory"]
        engine.delete_all(user_id="alice")
        assert not engine.get_all(filters={"user_id": "alice"})["results"]
        assert engine.get_all(filters={"user_id": "bob"})["results"]
        memory.add("account", "Prefers tables.", "manual", None, False)
        memory.add("account", "Prefers tables.", "chat", "source_room", False)
        memory._forget("account", None, "source_room")
        kept = memory.records("account")
        assert len(kept) == 1 and kept[0]["metadata"]["source_account"]
        print(
            "Shared embeddings, accounted mock extraction, hybrid search and isolated CRUD passed"
        )
    finally:
        engine.vector_store.client.delete_collection(engine.collection_name)
        if engine._entity_store:
            engine.vector_store.client.delete_collection(engine._entity_store.collection_name)
        engine.close()
        memory.writer.shutdown(wait=True)
        memory.readers.shutdown(wait=True)


if __name__ == "__main__":
    main()
