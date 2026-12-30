import asyncio
import json
import re
from collections.abc import AsyncIterator, Iterator
from functools import partial
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant import worker
from knowledge_assistant.clients.llm import finish_calls, gather_calls
from knowledge_assistant.indexing import extract as extracting
from knowledge_assistant.indexing import pipeline, statements
from knowledge_assistant.indexing.page_record import Page, document_record
from knowledge_assistant.knowledge import graph_store
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.usage.tracker import UsageTracker

# A page that holds markup and no words.
EMPTY_TABLE = "<table><tr><td> </td></tr></table>"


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


@pytest.mark.parametrize(
    ("failing", "started"),
    [({3}, 4), ({3, 4}, 4), (set(range(1, 10)), 2)],
    ids=["one page", "as many as run at once", "every page"],
)
async def test_the_first_failure_starts_no_further_call_and_the_running_ones_are_kept(
    failing: set[int], started: int
) -> None:
    begun, finished = [], []

    async def reads(page: int) -> str:
        begun.append(page)
        await asyncio.sleep(0)
        if page in failing:
            raise ValueError(f"page {page} failed")
        finished.append(page)
        return f"page {page}"

    with pytest.raises(ValueError, match=f"page {min(failing)} failed"):
        await finish_calls((partial(reads, page) for page in range(1, 10)), 2)
    assert begun == [*range(1, started + 1)]
    assert finished == [page for page in begun if page not in failing]


async def test_kept_calls_answer_in_the_order_they_were_given() -> None:
    async def reads(page: int) -> str:
        await asyncio.sleep(0.01 / page)
        return f"page {page}"

    calls = (partial(reads, page) for page in range(1, 4))
    assert await finish_calls(calls, 2) == ["page 1", "page 2", "page 3"]


async def test_a_page_that_cannot_be_read_fails_once_the_running_calls_have_ended() -> None:
    finished: list[str] = []

    async def reads() -> None:
        await asyncio.sleep(0.01)
        finished.append("page 1")

    def pages() -> Iterator:
        yield reads
        raise ValueError("page 2 is damaged")

    with pytest.raises(ValueError, match="page 2 is damaged"):
        await finish_calls(pages(), 2)
    assert finished == ["page 1"]


async def test_a_failed_stage_records_what_its_finished_calls_spent(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    updates: list[dict] = []

    class Documents:
        async def update_one(self, _: dict, update: dict) -> None:
            updates.append(update)

    monkeypatch.setattr(pipeline, "documents", Documents())

    async def work(tracker: UsageTracker, _: object) -> None:
        tracker.cost += 0.1
        raise RuntimeError("page 10 failed")

    document = {"_id": ObjectId(), "processing": {"round": 0, "attempts": 2}}
    with pytest.raises(RuntimeError):
        await pipeline.run_stage(document, "ocr", 10, work)
    [stage] = lineage_records["activities"].rows.values()
    assert stage["error"].startswith("Something went wrong in the app.")
    assert (stage["attempt"], stage["cost_usd"]) == (2, 0.1)
    assert updates[-1]["$inc"]["usage.cost_usd"] == 0.1


async def test_a_stage_records_each_answer_refused_on_the_way_to_one_accepted(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    updates: list[dict] = []

    class Writes:
        async def update_one(self, _: dict, update: dict) -> None:
            updates.append(update)

    monkeypatch.setattr(pipeline, "documents", Writes())

    async def work(tracker: UsageTracker, _: object) -> str:
        tracker.refused.append("Page 3: The table's cells do not make one grid.")
        return "read"

    document = {"_id": ObjectId(), "processing": {"round": 0, "attempts": 1}}
    assert await pipeline.run_stage(document, "ocr", 10, work) == "read"
    [stage] = lineage_records["activities"].rows.values()
    assert stage["refused"] == ["Page 3: The table's cells do not make one grid."]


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
    ("error", "stopped"),
    [
        (RuntimeError("extraction failed"), True),
        (ApiError(502, "UPSTREAM_ERROR", "The model misread it."), True),
        # An invalid file is the document's own fault, so the others go on.
        (ApiError(422, "SPREADSHEET_INVALID", "The workbook is invalid."), False),
    ],
)
async def test_a_failure_fails_its_document_at_once_and_one_from_outside_stops_the_queue(
    monkeypatch: pytest.MonkeyPatch, error: Exception, stopped: bool
) -> None:
    stored = Documents()
    monkeypatch.setattr(worker, "documents", stored)
    document = {"_id": ObjectId(), "processing": {"round": 0, "attempts": 1}}
    await worker.handle_failure(document, error)
    [(_, update)] = stored.updates
    change = update["$set"]
    assert (change["status"], change["processing.stopped"]) == ("failed", stopped)
    assert change["processing.error"].endswith(worker.STOPS) is stopped


async def test_a_claim_whose_worker_stopped_fails_and_stops_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    update = AsyncMock(return_value=SimpleNamespace(modified_count=1))
    monkeypatch.setattr(worker, "documents", SimpleNamespace(update_many=update))
    await worker.fail_abandoned()
    query, change = update.await_args.args
    assert query["status"] == "processing" and "processing.attempts" not in query
    assert change["$set"]["status"] == "failed" and change["$set"]["processing.stopped"]
    assert change["$set"]["processing.error"].endswith(worker.STOPS)


async def test_the_worker_claims_nothing_while_a_failure_stops_the_queue(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claimed = AsyncMock(return_value={"_id": ObjectId()})
    for held, expected in (({"_id": ObjectId()}, None), (None, claimed.return_value)):
        found = AsyncMock(return_value=held)
        monkeypatch.setattr(
            worker,
            "documents",
            SimpleNamespace(find_one=found, find_one_and_update=claimed),
        )
        assert await worker.claim() == expected
        assert found.await_args.args[0] == worker.STOPPED
    claimed.assert_awaited_once()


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
            first = re.sub(r"<[^>]*>", "", block["words"]).split()[0].removeprefix("⟨0⟩")
            said = [statements.Pointed(first=0, first_word=first, label=0, leads=False)]
            return statements.Split(blocks=[statements.Block(id=block["id"], statements=said)])
        self.asked.append("extract")
        return extracting.Extraction(entities=[], facts=[])


async def test_a_retry_repeats_no_paid_call(
    monkeypatch: pytest.MonkeyPatch, lineage_records: dict
) -> None:
    """The second attempt reads the first one's kept answers after its merge failed."""
    store: dict = {"chunks": [], "summary": None}

    async def update_one(_: dict, change: dict) -> None:
        store["summary"] = change.get("$set", {}).get("summary", store["summary"])

    async def store_chunks(_: dict, chunks: list[dict]) -> None:
        store["chunks"] = [dict(chunk) for chunk in chunks]

    def keeping(run: str, *keys: str):
        """One write of a stage's output, each passage naming the run, as the graph store's."""

        async def keep(chunks: list[dict]) -> None:
            for chunk in chunks:
                held = next(c for c in store["chunks"] if c["id"] == chunk["id"])
                held |= {key: chunk[key] for key in keys} | {run: "earlier-run"}

        return keep

    asked: list[str] = []
    model = _Model(asked)

    async def stored_chunks(_: str) -> list[dict]:
        return [dict(chunk) for chunk in store["chunks"]]

    async def describe(*_: object) -> tuple[str, str]:
        asked.append("summarize")
        return "A summary.", "summary-answer"

    read = AsyncMock(return_value=(["<p>Visitors sign in.</p>"], None))
    monkeypatch.setattr(pipeline, "documents", SimpleNamespace(update_one=update_one))
    monkeypatch.setattr(pipeline, "confirmed_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, "_read_document", read)
    monkeypatch.setattr(pipeline, "describe", describe)
    monkeypatch.setattr(pipeline, "document_chunks", stored_chunks)
    monkeypatch.setattr(pipeline, "store_chunks", store_chunks)
    monkeypatch.setattr(pipeline, "store_embeddings", keeping("embedding_activity"))
    monkeypatch.setattr(pipeline, "embedded", AsyncMock(return_value=[[1.0]]))
    monkeypatch.setattr(extracting, "chat_model", lambda *_, **__: model)
    found = keeping("extraction_activity", "extraction_answer")
    monkeypatch.setattr(extracting, "keep_extractions", found)
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: model)
    divided = keeping("statements_activity", "statements", "statements_answer")
    monkeypatch.setattr(statements, "keep_statements", divided)
    merge = AsyncMock(side_effect=RuntimeError("Judge failed"))
    monkeypatch.setattr(pipeline, "build_knowledge", merge)
    document = {
        "_id": ObjectId(),
        "filename": "Guide.pdf",
        "processing": {"round": 0, "attempts": 1},
    }
    ran = []
    for _ in range(2):
        with pytest.raises(RuntimeError, match="Judge failed"):
            await pipeline.index_document({**document, "summary": store["summary"]})
        names = [run["name"] for run in lineage_records["activities"].rows.values()]
        ran.append(sorted(names[len(sum(ran, [])) :]))
    assert sorted(asked) == ["extract", "split", "summarize"] and read.await_count == 1
    # The retry reads the passages, vectors and statements the first attempt committed.
    first = ["chunk", "embed", "extract", "merge", "split", "summarize"]
    assert ran == [first, ["extract", "merge"]]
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


async def test_a_file_without_any_text_fails_at_once_and_says_so_in_plain_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    stored = Documents()
    describe = AsyncMock()
    monkeypatch.setattr(pipeline, "documents", stored)
    monkeypatch.setattr(worker, "documents", stored)
    monkeypatch.setattr(pipeline.storage, "get_file", AsyncMock())
    monkeypatch.setattr(pipeline, "split_pages", AsyncMock(return_value=(p for p in ("1", "2"))))
    read = [Page("", []), Page(EMPTY_TABLE, ["answer"])]
    monkeypatch.setattr(pipeline, "transcribe", AsyncMock(return_value=read))
    monkeypatch.setattr(pipeline, "describe", describe)
    document = {"_id": ObjectId(), "source_format": "pdf", "page_count": 2}
    document |= {"processing": {"round": 0, "attempts": 1}}
    with pytest.raises(ApiError) as failed:
        await pipeline._store_passages(document)
    describe.assert_not_awaited()
    await worker.handle_failure(document, failed.value)
    change = stored.updates[-1][1]["$set"]
    assert change["status"] == "failed"
    assert change["processing.error"].startswith("No text was found. If the pages aren't blank")


@pytest.mark.parametrize("source_format", ["pdf", "xlsx"])
async def test_an_indexed_document_is_published_without_a_note(
    monkeypatch: pytest.MonkeyPatch, source_format: str
) -> None:
    change = AsyncMock()
    monkeypatch.setattr(pipeline, "documents", Documents())
    monkeypatch.setattr(pipeline, "confirmed_versions", AsyncMock(return_value=[]))
    monkeypatch.setattr(pipeline, "check_new_document", AsyncMock())
    monkeypatch.setattr(pipeline, "set_searchable", AsyncMock())
    monkeypatch.setattr(pipeline, "change_status", change)
    traced = AsyncMock(side_effect=lambda _: change.assert_not_awaited())
    monkeypatch.setattr(pipeline, "check_lineage", traced)
    monkeypatch.setattr(pipeline, "released", AsyncMock())
    document = {"_id": ObjectId(), "source_format": source_format, "page_count": 4}
    document |= {"processing": {"round": 0, "attempts": 1, "started_at": pipeline.now()}}
    await pipeline._review_and_finalize(document, [])
    # Its line is checked back to its runs before it is published.
    traced.assert_awaited_once_with(document["_id"])
    assert change.await_args.args[2:] == ("indexed", worker.WORKER)
    assert change.await_args.kwargs["extra"]["processing.error"] is None


async def test_a_read_document_is_stored_as_html_with_its_unconfirmed_blocks_marked(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pages = [Page("<h1>Leave</h1>", ["a"]), Page('<p data-unconfirmed="">12 &lt; 14 days</p>', [])]
    put = AsyncMock()
    stored = Documents()
    monkeypatch.setattr(pipeline, "documents", stored)
    monkeypatch.setattr(pipeline.storage, "get_file", AsyncMock())
    monkeypatch.setattr(pipeline.storage, "put_file", put)
    monkeypatch.setattr(pipeline, "split_pages", AsyncMock(return_value=(p for p in ("1", "2"))))
    monkeypatch.setattr(pipeline, "transcribe", AsyncMock(return_value=pages))
    document = {"_id": ObjectId(), "source_format": "pdf", "page_count": 2}
    document |= {"processing": {"round": 0, "attempts": 1}}
    assert await pipeline._read_document(document) == ([page.record for page in pages], None)
    assert put.await_args.args == (str(document["_id"]), "html", document_record(pages).encode())


async def test_a_passage_is_embedded_as_its_reader_sees_it(monkeypatch: pytest.MonkeyPatch) -> None:
    embed = AsyncMock(return_value=[[1.0]])
    monkeypatch.setattr(pipeline, "embedded", embed)
    table = "<table><tr><th>Dose</th><td>5 mg</td></tr></table>"
    await pipeline._embed_chunks(
        [{"text": table, "seen": "Dose\t5 mg", "section": None}], "a.pdf", AsyncMock()
    )
    assert embed.await_args.args == (["Dose\t5 mg"], ["a.pdf"])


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


async def test_the_worker_claims_again_at_once_and_waits_a_poll_when_none_is_queued(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    claims: list[bool] = []
    sleeps: list[float] = []
    queue = iter([True, True, False])

    async def index_next() -> bool:
        try:
            claims.append(found := next(queue))
        except StopIteration:
            raise StopLoop from None
        return found

    async def sleep(seconds: float) -> None:
        sleeps.append(seconds)

    monkeypatch.setattr(worker, "setup_logging", lambda: None)
    monkeypatch.setattr(worker.tracing, "setup", lambda: None)
    monkeypatch.setattr(worker, "start_http_server", lambda _: None)
    monkeypatch.setattr(worker, "hourly", AsyncMock())
    monkeypatch.setattr(worker, "maintain", AsyncMock())
    monkeypatch.setattr(worker, "index_next", index_next)
    monkeypatch.setattr(worker.asyncio, "sleep", sleep)
    with pytest.raises(StopLoop):
        await worker.run()
    assert claims == [True, True, False] and sleeps == [worker.POLL_SECONDS]


async def test_no_extraction_is_asked_for_while_the_finished_ones_wait_for_the_answer_store(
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

    async def keep(*_: object) -> str:
        # The driver repeats a save for a while before it gives up.
        await asyncio.sleep(0.1)
        assert len(asked) == 2
        raise ConnectionError("MongoDB is down")

    monkeypatch.setattr(extracting, "answered", keep)
    chunks = [
        {"id": str(n), "text": f"<p>Rule {n}.</p>", "seen": f"Rule {n}.", "section": None}
        | {
            "statements": json.dumps(
                [
                    {
                        "kind": "paragraph",
                        "label": "",
                        "text": f"Rule {n}.",
                        "block": 0,
                        "leads": False,
                    }
                ]
            )
        }
        for n in range(10)
    ]
    with acting("extract-run"), pytest.raises(ConnectionError):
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
    from knowledge_assistant.indexing import knowledge

    embedded = asyncio.Event()
    fact = {"chunk_id": "c1", "statement": "Injuries are reported.", "subject": "k", "object": None}
    fact |= {"based_on": None}
    # A name the sentence says that resolves to the subject's entity links nothing more.
    fact |= {"names": ["hse", "riddor"]}
    group = {"key": "k", "name": "RIDDOR", "type": "work", "kind": "regulation", "aliases": []}
    monkeypatch.setattr(knowledge, "group", lambda _: [group])
    monkeypatch.setattr(knowledge, "embed_groups", AsyncMock())

    async def embed(texts: list[str], titles: list[str]) -> list[list[float]]:
        embedded.set()
        return [[1.0]] * len(texts)

    async def resolve(space_id: str, groups: list[dict], tracker: UsageTracker) -> dict:
        await asyncio.wait_for(embedded.wait(), 1)
        return {"k": "e1", "hse": "e2", "riddor": "e1"}

    joined = AsyncMock()
    monkeypatch.setattr(knowledge, "embedded", embed)
    monkeypatch.setattr(knowledge, "resolve", resolve)
    monkeypatch.setattr(knowledge, "join_kinds", joined)
    document = {"filename": "RIDDOR.xlsx", "space_id": "s"}
    with acting("merge-run"):
        built = await knowledge.build_knowledge(
            document,
            [{"id": "c1", "text": "", "section": ""}],
            [([{"key": "k"}], [dict(fact)])],
            UsageTracker(),
        )
    assert built["facts"][0]["embedding"] == [1.0] and built["facts"][0]["subject"] == "e1"
    # Each fact and mention points to the activity that derived it from its extraction.
    assert built["facts"][0]["activity"] == built["mentions"][0]["activity"] == "merge-run"
    assert built["facts"][0]["names"] == ["e2"]
    # The document's kinds join the space's beside resolution.
    assert joined.await_args.args[:2] == ("s", ["regulation"])


async def test_a_failed_split_asks_for_no_extraction_and_the_embedding_beside_it_is_kept(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    finished: list[str] = []

    async def extract(*_: object) -> list:
        await asyncio.sleep(0.01)
        finished.append("extract")
        return []

    monkeypatch.setattr(pipeline, "documents", Documents())
    monkeypatch.setattr(pipeline, "confirmed_versions", AsyncMock(return_value=[]))
    stored = AsyncMock(
        return_value=[{"id": "c", "text": "<p>Page one.</p>", "seen": "Page one.", "section": None}]
    )
    monkeypatch.setattr(pipeline, "document_chunks", stored)
    kept = AsyncMock()
    monkeypatch.setattr(pipeline, "store_embeddings", kept)
    monkeypatch.setattr(pipeline, "embedded", AsyncMock(return_value=[[1.0]]))
    monkeypatch.setattr(pipeline, "extract", extract)
    monkeypatch.setattr(pipeline, "split", AsyncMock(side_effect=RuntimeError("Split failed")))
    document = {
        "_id": ObjectId(),
        "filename": "Guide.pdf",
        "processing": {"round": 0, "attempts": 1},
    }
    with pytest.raises(RuntimeError, match="Split failed"):
        await pipeline.index_document(document)
    # A fact cites its passage's statements, so no extraction is paid for without them.
    assert finished == []
    kept.assert_awaited_once()


async def test_chunks_embed_while_extraction_runs_and_then_show_their_progress(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    extracting, embedding, finish = asyncio.Event(), asyncio.Event(), asyncio.Event()
    shown: list[str] = []

    async def update_one(query: dict, change: dict) -> None:
        if stage := change.get("$set", {}).get("processing.stage"):
            shown.append(stage)

    async def embed(texts: list[str], titles: list[str]) -> list[list[float]]:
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
    stored = AsyncMock(
        return_value=[{"id": "c", "text": "<p>Page one.</p>", "seen": "Page one.", "section": None}]
    )
    monkeypatch.setattr(pipeline, "document_chunks", stored)
    monkeypatch.setattr(pipeline, "store_embeddings", AsyncMock())
    monkeypatch.setattr(pipeline, "embedded", embed)
    monkeypatch.setattr(pipeline, "extract", extract)
    monkeypatch.setattr(pipeline, "split", AsyncMock())
    monkeypatch.setattr(pipeline, "build_knowledge", finish_up)
    document = {
        "_id": ObjectId(),
        "filename": "Guide.pdf",
        "processing": {"round": 0, "attempts": 1},
    }
    with pytest.raises(RuntimeError, match="Stop after extraction"):
        await pipeline.index_document(document)
    assert shown[shown.index("extract") :][:2] == ["extract", "embed"]


async def test_a_failed_maintenance_task_is_counted_for_the_alert_and_stays_pending(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from types import SimpleNamespace

    from knowledge_assistant.metrics import MAINTENANCE_FAILURES

    class Rows(list):
        async def __aiter__(self) -> AsyncIterator[dict]:
            for row in self:
                yield row

    def find(query: dict, *_: object) -> Rows:
        return Rows([{"_id": ObjectId()}] if "search_sync_pending" in query else [])

    monkeypatch.setattr(worker, "documents", SimpleNamespace(find=find))
    monkeypatch.setattr(worker, "fail_abandoned", AsyncMock())
    monkeypatch.setattr(worker, "sync_search_state", AsyncMock(side_effect=RuntimeError("down")))
    before = MAINTENANCE_FAILURES.labels("search_sync")._value.get()
    await worker.maintain()
    assert MAINTENANCE_FAILURES.labels("search_sync")._value.get() == before + 1
