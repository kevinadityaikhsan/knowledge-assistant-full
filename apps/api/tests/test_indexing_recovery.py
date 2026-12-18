import asyncio
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant import worker
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import pipeline, statements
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
    ("attempts", "error", "status", "rest"),
    [
        (1, RuntimeError("extraction failed"), "queued", 60),
        (2, RuntimeError("extraction failed"), "queued", 600),
        (3, RuntimeError("extraction failed"), "failed", 0),
        # An invalid file fails the same way again, so its first failure is final.
        (1, ApiError(422, "SPREADSHEET_INVALID", "The workbook is invalid."), "failed", 0),
    ],
)
async def test_a_failed_attempt_is_repeated_until_the_last_or_a_client_error(
    monkeypatch: pytest.MonkeyPatch, attempts: int, error: Exception, status: str, rest: int
) -> None:
    stored = Documents()
    monkeypatch.setattr(worker, "documents", stored)
    document = {"_id": ObjectId(), "processing": {"attempts": attempts}}
    assert await worker.handle_failure(document, error) == rest
    assert [update["$set"]["status"] for _, update in stored.updates] == [status]


class _Model:
    """The extraction and split models, each answering every passage the same way."""

    def __init__(self, asked: list[str]) -> None:
        self.asked = asked

    def with_structured_output(self, *_: object, **__: object) -> "_Model":
        return self

    async def ainvoke(self, messages: list, **__: object) -> object:
        if messages[0][1] == statements.SPLIT_SYSTEM:
            self.asked.append("split")
            [block] = json.loads(messages[1][1])["blocks"]
            said = [statements.Statement(label=None, text=block["text"])]
            return statements.Split(blocks=[statements.Block(id=block["id"], statements=said)])
        self.asked.append("extract")
        return extracting.Extraction(entities=[], facts=[])


async def test_a_retry_repeats_no_paid_call(monkeypatch: pytest.MonkeyPatch) -> None:
    """The second attempt starts from the stored passages after the first one's merge failed."""
    store: dict = {"chunks": [], "summary": None}

    async def update_one(_: dict, change: dict) -> None:
        store["summary"] = change.get("$set", {}).get("summary", store["summary"])

    async def store_chunks(_: dict, chunks: list[dict]) -> None:
        store["chunks"] = [dict(chunk) for chunk in chunks]

    def keeping(*keys: str):
        async def keep(chunk: dict) -> None:
            held = next(c for c in store["chunks"] if c["id"] == chunk["id"])
            held |= {key: chunk[key] for key in keys}

        return keep

    asked: list[str] = []
    model = _Model(asked)

    async def stored_chunks(_: str) -> list[dict]:
        return [dict(chunk) for chunk in store["chunks"]]

    async def describe(*_: object) -> str:
        asked.append("summarize")
        return "A summary."

    read = AsyncMock(return_value=(["Visitors sign in."], None))
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update_one))
    monkeypatch.setattr(pipeline, "confirmed_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, "_read_document", read)
    monkeypatch.setattr(pipeline, "describe", describe)
    monkeypatch.setattr(pipeline, "document_chunks", stored_chunks)
    monkeypatch.setattr(pipeline, "store_chunks", store_chunks)
    monkeypatch.setattr(pipeline, "store_embeddings", AsyncMock())
    monkeypatch.setattr(pipeline, "embed", AsyncMock(return_value=[[1.0]]))
    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: model)
    monkeypatch.setattr(extracting, "keep_extraction", keeping("extraction", "extraction_key"))
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: model)
    monkeypatch.setattr(statements, "keep_statements", keeping("statements", "statements_key"))
    merge = AsyncMock(side_effect=RuntimeError("Judge failed"))
    monkeypatch.setattr(pipeline, "build_knowledge", merge)
    document = {"_id": ObjectId(), "filename": "Guide.pdf", "processing": {"attempts": 1}}
    for _ in range(2):
        with pytest.raises(RuntimeError, match="Judge failed"):
            await pipeline.index_document({**document, "summary": store["summary"]})
    assert sorted(asked) == ["extract", "split", "summarize"] and read.await_count == 1
    described, _, extractions, _ = merge.await_args.args
    assert described["summary"] == "A summary." and len(extractions) == 1


async def test_an_entity_refresh_failure_keeps_the_written_knowledge_marked_for_repair(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    marked = AsyncMock(return_value={"cleanup_entities": ["ent_a"]})
    pulled = AsyncMock()
    written: list[object] = []

    class Session:
        async def __aenter__(self) -> "Session":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def execute_write(self, work: object) -> None:
            written.append(work)

    stored = SimpleNamespace(find_one_and_update=marked, update_one=pulled)
    monkeypatch.setattr(graph_store, "documents", stored)
    monkeypatch.setattr(graph_store, "driver", SimpleNamespace(session=Session))
    monkeypatch.setattr(graph_store, "rows", AsyncMock(return_value=[{"ids": []}]))
    monkeypatch.setattr(
        graph_store, "refresh_entities", AsyncMock(side_effect=RuntimeError("mentions changed"))
    )
    document = {"_id": ObjectId(), "space_id": "finance"}
    await graph_store.replace_knowledge(document, {"entities": [{"id": "ent_a"}], "mentions": []})
    query, update = marked.await_args.args
    assert written and "processing" in query["status"]["$in"]
    assert update == {"$addToSet": {"cleanup_entities": {"$each": ["ent_a"]}}}
    pulled.assert_not_awaited()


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
    monkeypatch.setattr(worker, "index_next", AsyncMock(return_value=None))
    monkeypatch.setattr(worker, "MAINTENANCE_SECONDS", -1)
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    with pytest.raises(StopLoop):
        await worker.run()
    assert len(passes) == 2


async def test_the_queue_rests_after_a_failed_attempt_while_maintenance_goes_on(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    clock = [10_000.0]
    claims: list[float] = []
    maintained: list[float] = []
    # A failed attempt, its retry, the next document at once, then an empty queue.
    rests = iter([60, 0, None, None])

    async def sleep(seconds: float) -> None:
        clock[0] += seconds

    async def index_next() -> float | None:
        claims.append(clock[0] - 10_000)
        try:
            return next(rests)
        except StopIteration:
            raise StopLoop from None

    async def maintain() -> None:
        maintained.append(clock[0] - 10_000)

    monkeypatch.setattr(worker, "setup_logging", lambda: None)
    monkeypatch.setattr(worker.tracing, "setup", lambda: None)
    monkeypatch.setattr(worker, "start_http_server", lambda _: None)
    monkeypatch.setattr(worker, "hourly", AsyncMock())
    monkeypatch.setattr(worker, "maintain", maintain)
    monkeypatch.setattr(worker, "index_next", index_next)
    monkeypatch.setattr(worker, "MAINTENANCE_SECONDS", 20)
    monkeypatch.setattr(worker, "time", SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    with pytest.raises(StopLoop):
        await worker.run()
    assert claims == [0, 60, 60, 63, 66]
    assert [at for at in maintained if 0 < at < 60] == [21, 42]


async def test_no_extraction_is_asked_for_while_the_finished_ones_wait_for_the_store(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    class Model:
        def with_structured_output(self, *_: object, **__: object) -> "Model":
            return self

        async def ainvoke(self, *_: object, **__: object) -> extracting.Extraction:
            asked.append("extract")
            return extracting.Extraction(entities=[], facts=[])

    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: Model())
    monkeypatch.setattr(extracting.settings, "llm_concurrency", 2)

    async def keep(_: dict) -> None:
        # The driver repeats a save for a while before it gives up.
        await asyncio.sleep(0.1)
        assert len(asked) == 2
        raise ConnectionError("Neo4j is down")

    monkeypatch.setattr(extracting, "keep_extraction", keep)
    chunks = [{"id": str(n), "text": f"Rule {n}.", "section": None} for n in range(10)]
    with pytest.raises(ConnectionError):
        await extracting.extract(chunks, {}, UsageTracker(), AsyncMock())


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
        document, [{"id": "c1", "text": "", "section": ""}], [None], UsageTracker()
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
    stored = AsyncMock(return_value=[{"id": "c", "text": "Page one.", "section": None}])
    monkeypatch.setattr(pipeline, "document_chunks", stored)
    monkeypatch.setattr(pipeline, "store_embeddings", AsyncMock())
    monkeypatch.setattr(pipeline, "embed", embed)
    monkeypatch.setattr(pipeline, "extract", extract)
    monkeypatch.setattr(pipeline, "split", AsyncMock())
    monkeypatch.setattr(pipeline, "build_knowledge", finish_up)
    document = {"_id": ObjectId(), "filename": "Guide.pdf", "processing": {"attempts": 1}}
    with pytest.raises(RuntimeError, match="Stop after extraction"):
        await pipeline.index_document(document)
    assert shown[shown.index("extract") :][:2] == ["extract", "embed"]
