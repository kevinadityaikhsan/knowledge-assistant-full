"""The indexing pipeline for one claimed document, stage by stage."""

import asyncio
import logging
import time
import uuid
from collections.abc import Awaitable, Callable
from contextlib import closing
from functools import partial
from itertools import batched

from bson import ObjectId

from knowledge_assistant import tracing
from knowledge_assistant.clients import storage
from knowledge_assistant.clients.llm import Refused, error_kind, finish_calls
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
from knowledge_assistant.indexing.knowledge import build_knowledge, context, write_knowledge
from knowledge_assistant.indexing.lineage_check import check_lineage, released
from knowledge_assistant.indexing.ocr import split_pages, transcribe
from knowledge_assistant.indexing.page_breaks import continued
from knowledge_assistant.indexing.page_record import document_record
from knowledge_assistant.indexing.statements import split
from knowledge_assistant.indexing.suggest import write_questions
from knowledge_assistant.indexing.summary import describe
from knowledge_assistant.knowledge.graph_store import (
    document_chunks,
    set_searchable,
    store_chunks,
    store_embeddings,
)
from knowledge_assistant.lineage import activity, embedded, recorded, tracked
from knowledge_assistant.metrics import INDEXING_PROGRESS, INDEXING_STAGE
from knowledge_assistant.shared.errors import UNREACHABLE, ApiError
from knowledge_assistant.shared.html import seen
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


def failure(error: Exception) -> str:
    """Why work failed, in words for the document's readers, as the log keeps the error itself."""
    if isinstance(error, ApiError):
        return error.message
    if isinstance(error, Refused):
        return f"The model's answer failed a check: {error.reason} A retry asks the model again."
    kind = error_kind(error)
    if kind == "budget":
        return "The LLM budget is used up."
    if kind != "other":
        return "The model service failed to answer."
    if isinstance(error, UNREACHABLE):
        return "The app couldn't reach one of its services."
    return "Something went wrong in the app. The log of its worker names the cause."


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
    processing = document["processing"]
    subject = {"document": str(document_id)}
    clock = time.perf_counter()
    # The stage is the activity every item it writes points to, its code and models named once.
    async with recorded(
        subject, name, attempt=processing["attempts"], round=processing["round"]
    ) as ended:
        try:
            result = await work(tracker, progress)
        except Exception as error:
            ended["error"] = failure(error)
            raise
        else:
            INDEXING_STAGE.labels(name).observe(time.perf_counter() - clock)
            return result
        finally:
            usage = tracker.totals()
            ended |= tracked(tracker)
            await documents.update_one(
                {"_id": document_id},
                {"$inc": {f"usage.{key}": value for key, value in usage.items()}},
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
        vectors = await embedded([c["seen"] for c in batch], titles)
        for chunk, vector in zip(batch, vectors, strict=True):
            chunk["embedding"] = vector
        await progress(len(batch))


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

        async def ocr(tracker: UsageTracker, progress: Progress) -> list[str]:
            pdf = await storage.get_file(document_id, "pdf")
            with closing(await split_pages(pdf)) as pages:
                read = await transcribe(pages, tracker, progress)
            texts = [page.record for page in read]
            if not any(map(seen, texts)):
                message = "No text was found. If the pages aren't blank, upload a clearer copy."
                raise ApiError(422, "EMPTY_DOCUMENT", message)
            await storage.put_file(document_id, "html", document_record(read).encode())
            await documents.update_one(
                {"_id": document["_id"]}, {"$set": {"record_activity": activity()}}
            )
            return texts

        return await run_stage(document, "ocr", document["page_count"], ocr), None

    async def parse(_: UsageTracker, __: Progress) -> list[spreadsheets.Sheet]:
        return await asyncio.to_thread(
            spreadsheets.read,
            await storage.get_file(document_id, "source"),
            document["source_format"],
        )

    parsed = await run_stage(document, "parse", None, parse)

    async def tables(tracker: UsageTracker, progress: Progress) -> list[dict]:
        found, answers = await worksheet_tables(parsed, tracker, progress)
        await index_tables(document, found, answers)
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
        summary, answer = await describe(document["filename"], texts, tracker)
        written = {"summary": summary, "summary_answer": answer, "summary_activity": activity()}
        await documents.update_one({"_id": document["_id"]}, {"$set": written})
        return summary

    async def chunk_stage(tracker: UsageTracker, _: Progress) -> None:
        if native_chunks is None:
            pages, joined = await continued(texts, tracker)
            prepared = chunk_pages(pages, joined)
        else:
            prepared = native_chunks
        chunks = [{**c, "id": uuid.uuid4().hex, "seq": n} for n, c in enumerate(prepared)]
        await store_chunks(document, chunks)

    summary = await run_stage(document, "summarize", None, summarize_stage)
    await run_stage(document, "chunk", None, chunk_stage)
    return summary


def committed(chunks: list[dict], field: str) -> bool:
    """Whether a stage's one write reached every passage, each naming its run in `field`."""
    return bool(chunks) and all(chunk.get(field) for chunk in chunks)


async def _read_passages(document: dict, chunks: list[dict], older: list[dict]) -> list:
    """Embeds, divides and extracts the passages, a stage whose output is committed skipped."""
    done = [0]

    async def embed_stage(_: UsageTracker, __: Progress) -> None:
        async def count(step: int) -> None:
            done[0] += step

        await _embed_chunks(chunks, document["filename"], count)
        await store_embeddings(chunks)

    async def split_stage(tracker: UsageTracker, progress: Progress) -> None:
        # Text the compared edition already holds keeps its statements, so it shows no change.
        earlier = await document_chunks(str(older[0]["_id"])) if older else []
        await split(chunks, earlier, tracker, progress)

    async def extract_stage(tracker: UsageTracker, progress: Progress) -> list:
        return await extract(chunks, context(document), tracker, progress)

    # A retry reads what an earlier attempt committed, as each stage writes its output at once.
    divided = committed([c for c in chunks if c.get("kind") != "rows"], "statements_activity")
    embedding = None
    if not committed(chunks, "embedding_activity"):
        # The local encoder embeds the chunks while extraction waits on the model.
        embedding = asyncio.ensure_future(
            run_stage(document, "embed", len(chunks), embed_stage, shown=False)
        )

    async def read() -> list:
        # A fact cites the statements its passage was divided into.
        if not divided:
            await run_stage(document, "split", len(chunks), split_stage)
        found = await run_stage(document, "extract", len(chunks), extract_stage)
        if embedding is not None:
            await _show_until_done(document, "embed", embedding, done, len(chunks))
        return found

    if embedding is None:
        return await read()
    _, found = await finish_calls([lambda: embedding, read], 2)
    return found


async def index_document(document: dict) -> None:
    older = await confirmed_versions(document)
    document_id = str(document["_id"])
    with tracing.document_trace(document_id):
        chunks = await document_chunks(document_id)
        # A retry starts from the passages that an earlier attempt stored.
        if not chunks:
            document = {**document, "summary": await _store_passages(document)}
            chunks = await document_chunks(document_id)
        checked = await _read_passages(document, chunks, older)

        async def merge_stage(tracker: UsageTracker, _: Progress) -> dict:
            return await build_knowledge(document, chunks, checked, tracker)

        knowledge = await run_stage(document, "merge", None, merge_stage)
        checked.clear()

        await run_stage(document, "write", None, partial(_write_stage, document, knowledge))

        async def suggest_stage(tracker: UsageTracker, _: Progress) -> None:
            await write_questions(document["_id"], knowledge["facts"], tracker)

        await run_stage(document, "suggest", None, suggest_stage)
        await _review_and_finalize(document, chunks)


async def traced(document: dict, *, shown: bool = True) -> None:
    """Checks every item the document wrote back to its runs, then lets go of unnamed old runs."""

    async def lineage_stage(_: UsageTracker, __: Progress) -> None:
        await released(document["_id"], await check_lineage(document["_id"]))

    await run_stage(document, "lineage", None, lineage_stage, shown=shown)


async def _write_stage(document: dict, knowledge: dict, *_: object) -> None:
    if not await write_knowledge(document, knowledge, ("processing",)):
        raise ApiError(409, "INVALID_STATE", "The document is no longer available.")


async def _review_and_finalize(document: dict, chunks: list[dict]) -> None:
    """Compares the replaced version, checks conflicts, then switches to the new version."""
    older = await confirmed_versions(document)

    async def compare_stage(tracker: UsageTracker, _: Progress) -> None:
        await write_changes(document, older[0], chunks, tracker)

    if older:
        await run_stage(document, "compare", None, compare_stage)

    async def conflicts_stage(tracker: UsageTracker, _: Progress) -> None:
        await check_new_document(document, older, tracker)

    await run_stage(document, "conflicts", None, conflicts_stage)

    # Only a document whose every item leads back to its recorded runs is published.
    await traced(document)

    async def finalize_stage(_: UsageTracker, __: Progress) -> None:
        await _finalize(document, older)

    await run_stage(document, "finalize", None, finalize_stage)
