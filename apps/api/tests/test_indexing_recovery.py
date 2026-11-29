import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant import worker
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.indexing import pipeline
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker


async def test_a_failed_call_stops_the_others_and_is_raised_as_it_was() -> None:
    finished: list[str] = []

    async def fails() -> None:
        raise ValueError("page 10 failed")

    async def slow() -> None:
        await asyncio.sleep(0.2)
        finished.append("slow")

    with pytest.raises(ValueError, match="page 10 failed"):
        await gather_calls([slow(), fails()])
    await asyncio.sleep(0.3)
    assert finished == []


async def test_a_failed_stage_records_what_its_finished_calls_spent(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    updates: list[dict] = []

    class Documents:
        async def update_one(self, _: dict, update: dict) -> None:
            updates.append(update)

    monkeypatch.setattr(pipeline, "documents", Documents())

    async def work(tracker: UsageTracker, _: object) -> None:
        tracker.cost += 0.1
        raise RuntimeError("page 10 failed")

    document = {"_id": ObjectId(), "processing": {"attempts": 2}}
    with pytest.raises(RuntimeError):
        await pipeline.run_stage(document, "ocr", 10, work)
    stage = updates[-1]["$push"]["processing.stages"]
    assert stage["error"] == "RuntimeError: page 10 failed"
    assert (stage["attempt"], stage["cost_usd"]) == (2, 0.1)
    assert updates[-1]["$inc"]["usage.cost_usd"] == 0.1


class Documents:
    """Records the worker's document writes."""

    def __init__(self) -> None:
        self.updates: list[tuple[dict, dict]] = []
        self.queries: list[dict] = []

    async def update_one(self, query: dict, update: dict) -> SimpleNamespace:
        self.updates.append((query, update))
        return SimpleNamespace(modified_count=1)

    def find(self, query: dict, _: dict) -> "Documents":
        self.queries.append(query)
        return self

    def __aiter__(self) -> "Documents":
        return self

    async def __anext__(self) -> dict:
        raise StopAsyncIteration


@pytest.mark.parametrize(
    ("attempts", "error"),
    [
        (1, RuntimeError("extraction failed")),
        (3, RuntimeError("extraction failed")),
        # An invalid file fails the same way again, so its first failure is final.
        (1, ApiError(422, "SPREADSHEET_INVALID", "The workbook is invalid.")),
    ],
)
async def test_a_final_failure_removes_the_graph_data_its_attempt_left(
    monkeypatch: pytest.MonkeyPatch, attempts: int, error: Exception
) -> None:
    stored = Documents()
    clean = AsyncMock()
    monkeypatch.setattr(worker, "documents", stored)
    monkeypatch.setattr(worker, "clean_graph", clean)
    document = {"_id": ObjectId(), "processing": {"attempts": attempts}}
    await worker.handle_failure(document, error)
    marked = stored.updates[0][1]["$set"].get("graph_cleanup_pending")
    if attempts == worker.MAX_ATTEMPTS or isinstance(error, ApiError):
        assert marked is True
        clean.assert_awaited_once_with(document["_id"])
    else:
        assert marked is None
        clean.assert_not_awaited()


async def test_a_returned_review_removes_the_graph_data_even_when_removal_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    transition = AsyncMock()
    monkeypatch.setattr(worker, "change_status", transition)
    monkeypatch.setattr(worker, "clean_graph", AsyncMock(side_effect=RuntimeError("Neo down")))
    error = ApiError(409, "REPLACE_CONFIRMATION_REQUIRED", "Confirm the replacement.")
    await worker.handle_failure({"_id": ObjectId(), "processing": {"attempts": 1}}, error)
    assert transition.await_args.kwargs["extra"]["graph_cleanup_pending"] is True


async def test_maintenance_never_removes_graph_data_in_use(monkeypatch: pytest.MonkeyPatch) -> None:
    stored = Documents()
    monkeypatch.setattr(worker, "documents", stored)
    await worker.finish_cleanup()
    assert stored.queries[1] == {
        "graph_cleanup_pending": True,
        "status": {"$nin": ["processing", "indexed", "inactive"]},
    }


async def test_an_entity_refresh_failure_keeps_the_written_knowledge_marked_for_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = Documents()
    written: list[object] = []

    class Session:
        async def __aenter__(self) -> "Session":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute_write(self, work: object) -> None:
            written.append(work)

    monkeypatch.setattr(graph_store, "documents", stored)
    monkeypatch.setattr(graph_store, "driver", SimpleNamespace(session=Session))
    monkeypatch.setattr(
        graph_store, "refresh_entities", AsyncMock(side_effect=RuntimeError("mentions changed"))
    )
    document = {"_id": ObjectId(), "space_id": "finance"}
    await graph_store.write_knowledge(document, {"entities": [{"id": "ent_a"}], "mentions": []})
    assert written
    assert stored.updates == [
        ({"_id": document["_id"]}, {"$addToSet": {"cleanup_entities": {"$each": ["ent_a"]}}})
    ]


async def test_finalizing_skips_a_predecessor_deleted_meanwhile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    deleted, kept = {"_id": ObjectId()}, {"_id": ObjectId()}
    retired: list[ObjectId] = []

    async def retire(version: dict, *_: object, **__: object) -> None:
        if version is deleted:
            raise ApiError(409, "INVALID_STATE", "Not allowed while the document is deleted.")
        retired.append(version["_id"])

    monkeypatch.setattr(pipeline, "set_searchable", AsyncMock())
    monkeypatch.setattr(pipeline, "change_status", AsyncMock())
    monkeypatch.setattr(pipeline, "retire", retire)
    document = {"_id": ObjectId(), "processing": {"started_at": pipeline.now()}}
    await pipeline._finalize(document, [deleted, kept])
    assert retired == [kept["_id"]]


class StopLoop(BaseException):
    """Ends a loop that handles every Exception."""


async def test_the_worker_loop_survives_a_failing_store(monkeypatch: pytest.MonkeyPatch) -> None:
    passes: list[int] = []

    async def maintain() -> None:
        passes.append(1)
        if len(passes) == 1:
            raise ConnectionError("MongoDB is restarting")

    sleeps: list[float] = []

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)
        if len(sleeps) == 2:
            raise StopLoop

    monkeypatch.setattr(worker, "setup_logging", lambda: None)
    monkeypatch.setattr(worker.tracing, "setup", lambda: None)
    monkeypatch.setattr(worker, "start_http_server", lambda _: None)
    monkeypatch.setattr(worker, "hourly", AsyncMock())
    monkeypatch.setattr(worker, "maintain", maintain)
    monkeypatch.setattr(worker, "index_next", AsyncMock(return_value=False))
    monkeypatch.setattr(worker, "MAINTENANCE_SECONDS", -1)
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    with pytest.raises(StopLoop):
        await worker.run()
    assert len(passes) == 2


async def test_a_failed_heartbeat_write_is_retried_at_the_next_beat(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writes: list[int] = []

    async def update_one(*_: object) -> None:
        writes.append(1)
        if len(writes) == 1:
            raise ConnectionError("MongoDB is restarting")
        raise StopLoop

    monkeypatch.setattr(worker, "documents", SimpleNamespace(update_one=update_one))
    monkeypatch.setattr(worker, "HEARTBEAT_SECONDS", 0)
    with pytest.raises(StopLoop):
        await worker.heartbeat(ObjectId())
    assert len(writes) == 2


async def test_facts_embed_while_entities_resolve(monkeypatch: pytest.MonkeyPatch) -> None:
    from collections import Counter

    from knowledge_assistant.indexing import knowledge

    embedded = asyncio.Event()
    fact = {"chunk_id": "c1", "statement": "Injuries are reported.", "subject": "k", "object": None}
    monkeypatch.setattr(knowledge, "check", lambda *_: ([{"key": "k"}], [dict(fact)], Counter()))
    group = {"key": "k", "name": "RIDDOR", "type": "law", "aliases": []}
    monkeypatch.setattr(knowledge, "group", lambda _: [group])
    monkeypatch.setattr(knowledge, "embed_groups", AsyncMock())

    async def embed(kind: str, texts: list[str], titles: list[str]) -> list[list[float]]:
        embedded.set()
        return [[1.0]] * len(texts)

    async def resolve(space_id: str, groups: list[dict], tracker: UsageTracker) -> dict:
        await asyncio.wait_for(embedded.wait(), 1)
        return {"k": "e1"}

    monkeypatch.setattr(knowledge, "embed", embed)
    monkeypatch.setattr(knowledge, "resolve", resolve)
    document = {"filename": "RIDDOR.xlsx", "space_id": "s"}
    built = await knowledge.build_knowledge(
        document, [{"id": "c1", "section": ""}], [None], UsageTracker()
    )
    assert built["facts"][0]["embedding"] == [1.0] and built["facts"][0]["subject"] == "e1"


async def test_chunks_embed_while_extraction_runs_and_then_show_their_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extracting, embedding, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    shown: list[str] = []

    async def update_one(query: dict, change: dict) -> None:
        if stage := change.get("$set", {}).get("processing.stage"):
            shown.append(stage)

    async def embed(kind: str, texts: list[str], titles: list[str]) -> list[list[float]]:
        embedding.set()
        await asyncio.wait_for(extracting.wait(), 1)
        await finish.wait()
        return [[1.0]] * len(texts)

    async def extract(chunks: list, context: dict, tracker: object, progress: object) -> list:
        extracting.set()
        await asyncio.wait_for(embedding.wait(), 1)
        asyncio.get_running_loop().call_later(0.05, finish.set)
        return [None] * len(chunks)

    async def finish_up(*_: object) -> None:
        raise RuntimeError("Stop after extraction")

    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update_one))
    monkeypatch.setattr(pipeline, "PROGRESS_SECONDS", 0.01)
    monkeypatch.setattr(pipeline, "confirmed_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, "clean_graph", AsyncMock())
    monkeypatch.setattr(pipeline, "_read_document", AsyncMock(return_value=(["Page one."], None)))
    monkeypatch.setattr(pipeline, "describe", AsyncMock(return_value="A summary."))
    monkeypatch.setattr(pipeline, "embed", embed)
    monkeypatch.setattr(pipeline, "extract", extract)
    monkeypatch.setattr(pipeline, "build_knowledge", finish_up)
    document = {"_id": ObjectId(), "filename": "Guide.pdf", "processing": {"attempts": 1}}
    with pytest.raises(RuntimeError, match="Stop after extraction"):
        await pipeline.index_document(document)
    assert shown[shown.index("extract") :][:2] == ["extract", "embed"]
