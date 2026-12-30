from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from held import with_statements

from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import pipeline, rebuild, suggest
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


async def test_failed_rebuild_preparation_preserves_the_working_graph_and_records_usage(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    document = {
        "_id": ObjectId(),
        "filename": "Policy.pdf",
        "processing": {"round": 0, "attempts": 1},
    }
    monkeypatch.setattr(rebuild, "document_chunks", AsyncMock(return_value=[{"text": "Old rule"}]))
    rounded = {**document, "processing": {"round": 1, "attempts": 1}}
    monkeypatch.setattr(
        rebuild, "documents", SimpleNamespace(find_one_and_update=AsyncMock(return_value=rounded))
    )
    publish = AsyncMock()
    monkeypatch.setattr("knowledge_assistant.indexing.knowledge.replace_knowledge", publish)
    writes = AsyncMock()
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=writes))

    async def fail(
        chunks: list[dict], context: dict, tracker: UsageTracker, progress: pipeline.Progress
    ) -> list:
        tracker.cost += 0.01
        raise RuntimeError("Provider failed")

    monkeypatch.setattr(rebuild, "extract", fail)
    with pytest.raises(RuntimeError, match="Provider failed"):
        await rebuild.rebuild_document(document)
    publish.assert_not_awaited()
    # A rebuild is an attempt of its own, so its runs stand in the next round.
    assert {run["round"] for run in lineage_records["activities"].rows.values()} == {1}
    # The failed step is an activity of its own, with its code, its error and the usage it spent.
    change = writes.await_args.args[1]
    spent = {"usage.input_tokens": 0, "usage.output_tokens": 0, "usage.cost_usd": 0.01}
    assert change["$inc"] == spent
    [stage] = lineage_records["activities"].rows.values()
    assert (stage["name"], stage["attempt"]) == ("extract", 1) and stage["_id"] and stage["code"]
    assert stage["error"].startswith("Something went wrong")


async def test_a_suggestion_failure_stops_indexing_and_records_its_stage(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    updates = []

    async def update(query: dict, change: dict) -> None:
        updates.append(change)

    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update))
    stored = SimpleNamespace(find_one=AsyncMock(return_value={"filename": "Policy.pdf"}))
    monkeypatch.setattr(suggest, "documents", stored)
    monkeypatch.setattr(suggest, "suggest", AsyncMock(side_effect=RuntimeError("Provider failed")))
    document = {"_id": ObjectId(), "processing": {"round": 0, "attempts": 1}}

    async def questions(tracker: UsageTracker, progress: pipeline.Progress) -> None:
        tracker.cost += 0.02
        await suggest.write_questions(document["_id"], [], tracker)

    with pytest.raises(RuntimeError, match="Provider failed"):
        await pipeline.run_stage(document, "suggest", None, questions)
    [stage] = lineage_records["activities"].rows.values()
    assert stage["name"] == "suggest"
    assert stage["error"].startswith("Something went wrong in the app.")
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

    checked = AsyncMock(return_value=(0, 0.0))
    monkeypatch.setattr(rebuild, "rebuild_document", rebuild_document)
    monkeypatch.setattr(rebuild, "swept", checked)
    monkeypatch.setattr(rebuild, "driver", SimpleNamespace(close=AsyncMock()))
    await rebuild.main(None)
    assert rebuilt == [kept]
    checked.assert_awaited_once()


async def test_a_rebuild_keeps_each_extraction_when_a_later_step_fails(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    chunks = with_statements([{"id": "c", "text": "<p>Visitors sign in.</p>", "section": None}])
    monkeypatch.setattr(rebuild, "document_chunks", AsyncMock(return_value=chunks))

    class Model:
        def with_structured_output(self, *_: object, **__: object) -> "Model":
            return self

        async def ainvoke(self, *_: object, **__: object) -> extracting.Extraction:
            return extracting.Extraction(entities=[], facts=[])

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    kept = AsyncMock()
    monkeypatch.setattr(extracting, "keep_extractions", kept)
    monkeypatch.setattr(
        rebuild, "build_knowledge", AsyncMock(side_effect=RuntimeError("Judge failed"))
    )
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=AsyncMock()))
    document = {
        "_id": ObjectId(),
        "filename": "Policy.pdf",
        "processing": {"round": 0, "attempts": 1},
    }
    monkeypatch.setattr(
        rebuild,
        "documents",
        SimpleNamespace(
            find_one_and_update=AsyncMock(
                return_value={**document, "processing": {"round": 1, "attempts": 1}}
            )
        ),
    )
    with pytest.raises(RuntimeError, match="Judge failed"):
        await rebuild.rebuild_document(document)
    assert kept.await_args.args[0][0]["extraction_answer"] in lineage_records["answers"].rows
