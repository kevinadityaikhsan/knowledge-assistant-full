"""The embedding service, encoding queries and documents with EmbeddingGemma 2 on CPU."""

import asyncio
import itertools
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import Annotated, Literal, Protocol, Self

import torch
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field, model_validator
from sentence_transformers import SentenceTransformer

MODEL_ID = "google/embeddinggemma-2"
MODEL_REVISION = "f9972ac22e696a105c482202646979e33e4b5a1e"
QUERY_PROMPT = "task: search result | query: "
# Requests a caller still awaits, beyond which more are refused with retry information.
QUEUE_CAPACITY = 8
# Padded tokens in one encode, which batches short texts and leaves each long passage alone.
BATCH_TOKENS = 1024
BATCH_TEXTS = 32
# Questions are encoded before indexing work, which waits between its batches.
QUERY, DOCUMENT = 0, 1

model: SentenceTransformer | None = None
encoder: ThreadPoolExecutor | None = None
consumer: asyncio.Task | None = None
admitted = 0


class EmbedRequest(BaseModel):
    type: Literal["query", "document"]
    inputs: list[Annotated[str, Field(max_length=32_000)]] = Field(min_length=1, max_length=64)
    titles: list[Annotated[str, Field(max_length=1000)] | None] | None = None

    @model_validator(mode="after")
    def titles_match_inputs(self) -> Self:
        if self.titles is not None and len(self.titles) != len(self.inputs):
            raise ValueError("titles must have one entry per input")
        return self

    def texts(self) -> list[str]:
        if self.type == "query":
            return [QUERY_PROMPT + text for text in self.inputs]
        titles = self.titles or [None] * len(self.inputs)
        return [
            f"title: {title or 'none'} | text: {text}"
            for title, text in zip(titles, self.inputs, strict=True)
        ]


class Receive(Protocol):
    async def receive(self) -> dict: ...


class EncoderStopped(Exception):
    pass


@dataclass
class Job:
    texts: list[str]
    result: asyncio.Future[dict]
    vectors: list[list[float]] = field(default_factory=list)


pending: asyncio.PriorityQueue[tuple[int, int, Job]] = asyncio.PriorityQueue()
arrivals = itertools.count()


def error(status: int, code: str, message: str, retry: bool = False) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "details": None}},
        status_code=status,
        headers={"Retry-After": "1"} if retry else None,
    )


def batch_size(texts: list[str]) -> int:
    """How many of the texts, from the first, fit one encode's padded-token budget."""
    found = model.tokenizer(texts[:BATCH_TEXTS])
    count = longest = 0
    for ids in found["input_ids"]:
        if count and max(longest, len(ids)) * (count + 1) > BATCH_TOKENS:
            break
        longest, count = max(longest, len(ids)), count + 1
    return count


def encode(job: Job) -> None:
    """Encodes the job's next batch."""
    rest = job.texts[len(job.vectors) :]
    batch = rest[: batch_size(rest)]
    found = model.encode(batch, normalize_embeddings=True, batch_size=len(batch))
    job.vectors.extend(found.tolist())


async def encode_requests() -> None:
    while True:
        priority, arrival, job = await pending.get()
        try:
            if job.result.done():
                continue
            await asyncio.get_running_loop().run_in_executor(encoder, encode, job)
            if job.result.done():
                continue
            if len(job.vectors) < len(job.texts):
                pending.put_nowait((priority, arrival, job))
            else:
                job.result.set_result({"vectors": job.vectors})
        except Exception as failure:
            if not job.result.done():
                job.result.set_exception(failure)
        finally:
            pending.task_done()
            del job


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global model, encoder, consumer
    # Disable vision and audio components to keep the CPU runtime limited to text embeddings.
    model = SentenceTransformer(
        MODEL_ID,
        revision=MODEL_REVISION,
        device="cpu",
        config_kwargs={"vision_config": None, "audio_config": None},
        model_kwargs={"torch_dtype": torch.float32},
    )
    # One worker keeps encodes from overlapping on the CPU.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="encoder") as encoder:
        consumer = asyncio.create_task(encode_requests())
        try:
            yield
        finally:
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer
            while not pending.empty():
                _, _, job = pending.get_nowait()
                if not job.result.done():
                    job.result.set_exception(EncoderStopped())


app = FastAPI(title="Knowledge Assistant embedding", lifespan=lifespan)
Instrumentator(excluded_handlers=["/metrics", "/health"]).instrument(app).expose(
    app, include_in_schema=False
)


@app.exception_handler(EncoderStopped)
async def stopped(*_: object) -> JSONResponse:
    return error(503, "ENCODER_BUSY", "The encoder is restarting.", retry=True)


@app.exception_handler(Exception)
async def failed(*_: object) -> JSONResponse:
    return error(500, "ENCODER_ERROR", "The texts could not be encoded.")


@app.get("/health", response_model=None)
async def health() -> dict | JSONResponse:
    if consumer is None or consumer.done():
        return error(503, "ENCODER_STOPPED", "The encoder is not running.")
    return {
        "status": "ok",
        "model": MODEL_ID,
        "queued_requests": admitted,
        "queue_capacity": QUEUE_CAPACITY,
    }


async def disconnected(request: Receive) -> None:
    while (await request.receive())["type"] != "http.disconnect":
        pass


@app.post("/embed", response_model=None)
async def embed(body: EmbedRequest, request: Request) -> dict | JSONResponse:
    """Vectors for the inputs, freeing a disconnected caller's place at once."""
    global admitted
    if admitted >= QUEUE_CAPACITY:
        return error(503, "ENCODER_BUSY", "Encoder queue is full.", retry=True)
    result = asyncio.get_running_loop().create_future()
    admitted += 1

    def finished(_: asyncio.Future) -> None:
        global admitted
        admitted -= 1

    result.add_done_callback(finished)
    priority = QUERY if body.type == "query" else DOCUMENT
    pending.put_nowait((priority, next(arrivals), Job(body.texts(), result)))
    gone = asyncio.ensure_future(disconnected(request))
    try:
        await asyncio.wait({result, gone}, return_when=asyncio.FIRST_COMPLETED)
    finally:
        gone.cancel()
        if not result.done():
            result.cancel()
    if result.cancelled():
        return error(503, "CLIENT_GONE", "The caller disconnected.")
    return result.result()
