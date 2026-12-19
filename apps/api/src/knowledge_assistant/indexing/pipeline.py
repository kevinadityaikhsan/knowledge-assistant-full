"""The indexing pipeline for one claimed document, stage by stage."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import closing
from itertools import batched

from bson import ObjectId

from knowledge_assistant import tracing
from knowledge_assistant.clients import storage
from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.service import (
    KNOWLEDGE_STATUSES,
    WORKER,
    change_status,
    confirmed_versions,
    retire,
)
from knowledge_assistant.indexing.changes import write_changes
from knowledge_assistant.indexing.chunking import chunk_pages, chunk_sheets
from knowledge_assistant.indexing.conflicts import check_new_document
from knowledge_assistant.indexing.extract import extract
from knowledge_assistant.indexing.knowledge import build_knowledge, context
from knowledge_assistant.indexing.ocr import split_pages, transcribe
from knowledge_assistant.indexing.statements import split
from knowledge_assistant.indexing.suggest import write_questions
from knowledge_assistant.indexing.summary import describe
from knowledge_assistant.knowledge.graph_store import (
    document_chunks,
    replace_knowledge,
    set_searchable,
    store_chunks,
    store_embeddings,
)
from knowledge_assistant.metrics import INDEXING_PROGRESS, INDEXING_STAGE
from knowledge_assistant.shared.errors import ApiError
from knowledge_assistant.shared.time import now
from knowledge_assistant.tables.index import (
    index_tables,
    search_inputs,
    slices,
    tabled,
    worksheet_tables,
)
from knowledge_assistant.usage.tracker import UsageTracker

EMBED_BATCH = 8
# How often a background stage's progress refreshes while it is the only work left.
PROGRESS_SECONDS = 5
logger = logging.getLogger(__name__)

Progress = Callable[[int], Awaitable[None]]


async def run_stage[T](
    document: dict,
    name: str,
    total: int | None,
    work: Callable[[UsageTracker, Progress], Awaitable[T]],
    *,
    shown: bool = True,
) -> T:
    """Runs one stage and records its duration, usage and any error, and if `shown` its progress."""
    document_id: ObjectId = document["_id"]
    progress_value = {"done": 0, "total": total} if total else None
    if shown:
        await documents.update_one(
            {"_id": document_id},
            {"$set": {"processing.stage": name, "processing.progress": progress_value}},
        )

    async def progress(step: int) -> None:
        INDEXING_PROGRESS.set_to_current_time()
        if shown:
            await documents.update_one(
                {"_id": document_id}, {"$inc": {"processing.progress.done": step}}
            )

    INDEXING_PROGRESS.set_to_current_time()
    tracker = UsageTracker()
    stage: dict = {"name": name, "attempt": document["processing"]["attempts"], "started_at": now()}
    clock = time.perf_counter()
    try:
        result = await work(tracker, progress)
    except Exception as error:
        stage["error"] = f"{type(error).__name__}: {error}"[:300]
        raise
    else:
        INDEXING_STAGE.labels(name).observe(time.perf_counter() - clock)
        return result
    finally:
        usage = tracker.totals()
        stage |= {"duration_ms": round((time.perf_counter() - clock) * 1000), **usage}
        await documents.update_one(
            {"_id": document_id},
            {
                "$push": {"processing.stages": stage},
                "$inc": {f"usage.{key}": value for key, value in usage.items()},
            },
        )


async def _show_until_done(
    document: dict, name: str, task: asyncio.Future, done: list[int], total: int
) -> None:
    """Shows a background stage's progress once it is the only work left, until it finishes."""
    while not task.done():
        await documents.update_one(
            {"_id": document["_id"]},
            {
                "$set": {
                    "processing.stage": name,
                    "processing.progress": {"done": done[0], "total": total},
                }
            },
        )
        await asyncio.wait({task}, timeout=PROGRESS_SECONDS)


async def _embed_chunks(chunks: list[dict], filename: str, progress: Progress) -> None:
    for batch in batched(chunks, EMBED_BATCH, strict=False):
        titles = [f"{filename} · {c['section']}" if c["section"] else filename for c in batch]
        vectors = await embed("document", [c["text"] for c in batch], titles)
        for chunk, vector in zip(batch, vectors, strict=True):
            chunk["embedding"] = vector
        await progress(len(batch))


async def run_optional_stage(
    document: dict, name: str, work: Callable[[UsageTracker, Progress], Awaitable[None]]
) -> None:
    """A stage whose failure leaves the document indexed and its work to the hourly maintenance."""
    try:
        await run_stage(document, name, None, work)
    except Exception:
        logger.exception("Indexing stage %s of %s failed and runs later", name, document["_id"])


async def _finalize(document: dict, older: list[dict]) -> None:
    """Publishes the document before retiring older versions, so one is always searchable."""
    await set_searchable(str(document["_id"]), True)
    finished = now()
    started = document["processing"]["started_at"]
    await change_status(
        document,
        ("processing",),
        "indexed",
        WORKER,
        extra={
            "processing.stage": None,
            "processing.progress": None,
            "processing.error": None,
            "processing.finished_at": finished,
            "processing.duration_ms": round((finished - started).total_seconds() * 1000),
        },
    )
    for version in older:
        try:
            await retire(
                version,
                KNOWLEDGE_STATUSES,
                "replaced",
                WORKER,
                extra={"replaced_by": document["_id"], "replaced_at": now()},
            )
        except ApiError as error:
            # A version an admin deleted meanwhile is already retired.
            if error.code != "INVALID_STATE":
                raise


async def _read_document(document: dict) -> tuple[list[str], list[dict] | None]:
    document_id = str(document["_id"])
    if document.get("source_format") not in spreadsheets.FORMATS:
        with closing(split_pages(await storage.get_file(document_id, "pdf"))) as pages:

            async def ocr(tracker: UsageTracker, progress: Progress) -> list[str]:
                return await transcribe(pages, tracker, progress)

            return await run_stage(document, "ocr", document["page_count"], ocr), None

    async def parse(_: UsageTracker, __: Progress) -> list[spreadsheets.Sheet]:
        if not document.get("original_available"):
            raise spreadsheets.invalid("The original spreadsheet is required for indexing.")
        return await asyncio.to_thread(
            spreadsheets.read,
            await storage.get_file(document_id, "source"),
            document["source_format"],
        )

    parsed = await run_stage(document, "parse", None, parse)

    async def tables(tracker: UsageTracker, progress: Progress) -> list[dict]:
        found = await worksheet_tables(parsed, tracker, progress)
        await index_tables(document, found)
        # Table rows are queried with SQL, and search reads each text column value once in its row.
        inputs = {
            (table.layout.worksheet, table.layout.region): search_inputs(index, table)
            for index, table in enumerate(found)
        }
        return await asyncio.to_thread(chunk_sheets, slices(parsed, found), inputs)

    prepared = await run_stage(document, "tables", len(tabled(parsed)), tables)
    openings: dict[str, str] = {}
    for chunk in prepared:
        openings.setdefault(chunk["worksheet"], chunk["text"])
    return list(openings.values()), prepared


async def _store_passages(document: dict) -> str:
    """Reads, describes and cuts a document, storing its passages last, and returns its summary."""
    texts, native_chunks = await _read_document(document)

    async def summarize_stage(tracker: UsageTracker, _: Progress) -> str:
        summary = await describe(document["filename"], texts, tracker)
        await documents.update_one({"_id": document["_id"]}, {"$set": {"summary": summary}})
        return summary

    async def chunk_stage(_: UsageTracker, __: Progress) -> None:
        prepared = native_chunks if native_chunks is not None else chunk_pages(texts)
        chunks = [{**c, "id": uuid.uuid4().hex, "seq": n} for n, c in enumerate(prepared)]
        await store_chunks(document, chunks)

    summary = await run_stage(document, "summarize", None, summarize_stage)
    await run_stage(document, "chunk", None, chunk_stage)
    return summary


async def index_document(document: dict) -> None:
    older = await confirmed_versions(document)
    document_id = str(document["_id"])
    with tracing.document_trace(document_id):
        chunks = await document_chunks(document_id)
        # A retry starts from the passages and extractions that an earlier attempt stored.
        if not chunks:
            document = {**document, "summary": await _store_passages(document)}
            chunks = await document_chunks(document_id)
        embedded = [0]

        async def embed_stage(_: UsageTracker, __: Progress) -> None:
            async def count(step: int) -> None:
                embedded[0] += step

            await _embed_chunks(chunks, document["filename"], count)
            await store_embeddings(chunks)

        # The local encoder embeds the chunks while extraction waits on the model.
        embedding = asyncio.ensure_future(
            run_stage(document, "embed", len(chunks), embed_stage, shown=False)
        )

        async def extract_stage(tracker: UsageTracker, progress: Progress) -> list:
            return await extract(chunks, context(document), tracker, progress)

        async def read() -> list:
            extractions = await run_stage(document, "extract", len(chunks), extract_stage)
            await _show_until_done(document, "embed", embedding, embedded, len(chunks))
            return extractions

        async def split_stage(tracker: UsageTracker, progress: Progress) -> None:
            # Text the compared edition already holds keeps its statements, so it shows no change.
            earlier = await document_chunks(str(older[0]["_id"])) if older else []
            await split(chunks, earlier, tracker, progress)

        splitting = run_stage(document, "split", len(chunks), split_stage, shown=False)
        _, extractions, _ = await gather_calls([embedding, read(), splitting])

        async def merge_stage(tracker: UsageTracker, _: Progress) -> dict:
            knowledge = await build_knowledge(document, chunks, extractions, tracker)
            await documents.update_one(
                {"_id": document["_id"]}, {"$set": {"knowledge": knowledge["stats"]}}
            )
            return knowledge

        knowledge = await run_stage(document, "merge", None, merge_stage)
        extractions.clear()

        async def write_stage(_: UsageTracker, __: Progress) -> None:
            await replace_knowledge(document, knowledge)

        await run_stage(document, "write", None, write_stage)

        async def suggest_stage(tracker: UsageTracker, _: Progress) -> None:
            title = context(document)["title"]
            await write_questions(document["_id"], title, knowledge["facts"], tracker)

        await run_optional_stage(document, "suggest", suggest_stage)
        await _review_and_finalize(document, chunks)


async def _review_and_finalize(document: dict, chunks: list[dict]) -> None:
    """Compares the replaced version, checks conflicts, then switches to the new version."""
    older = await confirmed_versions(document)

    async def compare_stage(tracker: UsageTracker, _: Progress) -> None:
        await write_changes(document, older[0], chunks, tracker)

    if older:
        await run_stage(document, "compare", None, compare_stage)

    async def conflicts_stage(tracker: UsageTracker, _: Progress) -> None:
        await check_new_document(document, older, tracker)

    await run_optional_stage(document, "conflicts", conflicts_stage)

    async def finalize_stage(_: UsageTracker, __: Progress) -> None:
        await _finalize(document, older)

    await run_stage(document, "finalize", None, finalize_stage)
