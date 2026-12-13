from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from neo4j.exceptions import ServiceUnavailable

from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import pipeline, rebuild, suggest
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


async def test_failed_rebuild_preparation_preserves_the_working_graph_and_records_usage(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    document = {"_id": ObjectId(), "filename": "Policy.pdf"}
    monkeypatch.setattr(rebuild, "document_chunks", AsyncMock(return_value=[{"text": "Old rule"}]))
    publish = AsyncMock()
    monkeypatch.setattr(rebuild, "replace_knowledge", publish)
    writes = AsyncMock()
    monkeypatch.setattr(rebuild, "documents", SimpleNamespace(update_one=writes))

    async def fail(
        chunks: list[dict], context: dict, tracker: UsageTracker, progress: pipeline.Progress
    ) -> list:
        tracker.cost += 0.01
        raise RuntimeError("Provider failed")

    monkeypatch.setattr(rebuild, "extract", fail)
    with pytest.raises(RuntimeError, match="Provider failed"):
        await rebuild.rebuild_document(document)
    publish.assert_not_awaited()
    assert writes.await_args.args[1] == {
        "$inc": {"usage.input_tokens": 0, "usage.output_tokens": 0, "usage.cost_usd": 0.01}
    }


async def test_optional_suggestion_failure_is_recorded_without_stopping_indexing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updates = []

    async def update(query: dict, change: dict) -> None:
        updates.append(change)

    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update))
    monkeypatch.setattr(suggest, "suggest", AsyncMock(side_effect=RuntimeError("Provider failed")))
    document = {"_id": ObjectId(), "processing": {"attempts": 1}}

    async def optional(tracker: UsageTracker, progress: pipeline.Progress) -> None:
        tracker.cost += 0.02
        await suggest.write_questions(document["_id"], "Policy", [], tracker)

    await pipeline.run_optional_stage(document, "suggest", optional)
    stage = updates[-1]["$push"]["processing.stages"]
    assert stage["name"] == "suggest"
    assert stage["error"] == "RuntimeError: Provider failed"
    assert stage["cost_usd"] == 0.02


async def test_a_rebuild_skips_a_document_deleted_while_it_runs(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted = {"_id": ObjectId(), "filename": "Old.pdf", "space_id": "finance"}
    kept = {"_id": ObjectId(), "filename": "Policy.pdf", "space_id": "finance"}
    found = SimpleNamespace(to_list=AsyncMock(return_value=[deleted, kept]))
    monkeypatch.setattr(
        rebuild,
        "documents",
        SimpleNamespace(
            count_documents=AsyncMock(return_value=0),
            find=lambda *_: SimpleNamespace(sort=lambda *_: found),
        ),
    )
    rebuilt: list[dict] = []

    async def rebuild_document(document: dict) -> None:
        if document is deleted:
            raise ApiError(409, "INVALID_STATE", "The document is no longer available.")
        rebuilt.append(document)

    checked = AsyncMock(return_value=0)
    monkeypatch.setattr(rebuild, "rebuild_document", rebuild_document)
    monkeypatch.setattr(rebuild, "find_conflicts", checked)
    monkeypatch.setattr(rebuild, "driver", SimpleNamespace(close=AsyncMock()))
    await rebuild.main(None)
    assert rebuilt == [kept]
    checked.assert_awaited_once()


async def test_a_rebuild_keeps_each_extraction_when_a_later_step_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    chunks = [{"id": "c", "text": "Visitors sign in.", "section": None}]
    monkeypatch.setattr(rebuild, "document_chunks", AsyncMock(return_value=chunks))

    class Model:
        def with_structured_output(self, *_: object, **__: object) -> "Model":
            return self

        async def ainvoke(self, *_: object, **__: object) -> extracting.Extraction:
            return extracting.Extraction(entities=[], facts=[])

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    kept = AsyncMock()
    monkeypatch.setattr(extracting, "keep_extraction", kept)
    monkeypatch.setattr(
        rebuild, "build_knowledge", AsyncMock(side_effect=RuntimeError("Judge failed"))
    )
    monkeypatch.setattr(rebuild, "documents", SimpleNamespace(update_one=AsyncMock()))
    with pytest.raises(RuntimeError, match="Judge failed"):
        await rebuild.rebuild_document({"_id": ObjectId(), "filename": "Policy.pdf"})
    assert kept.await_args.args[0]["extraction_key"] == chunks[0]["extraction_key"]


async def test_a_failed_save_of_an_extraction_keeps_the_extraction(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(graph_store, "rows", AsyncMock(side_effect=ServiceUnavailable("down")))
    await graph_store.keep_extraction({"id": "c", "extraction": "{}", "extraction_key": "k"})
