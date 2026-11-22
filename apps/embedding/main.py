"""Embedding service: EmbeddingGemma 2 text encoder on CPU.

Queries use the search-query prompt; documents use the "title: ... | text: ..." format, both as
recommended by the model card. Vectors are L2-normalized, 768 dimensions.
"""

import asyncio
import threading
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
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
# Requests a caller still awaits, waiting or encoding; more are refused with retry information.
QUEUE_CAPACITY = 8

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


pending: asyncio.Queue[tuple[EmbedRequest, asyncio.Future[dict], threading.Event]] = asyncio.Queue()


def error(status: int, code: str, message: str, retry: bool = False) -> JSONResponse:
    return JSONResponse(
        {"error": {"code": code, "message": message, "details": None}},
        status_code=status,
        headers={"Retry-After": "1"} if retry else None,
    )


def encode(texts: list[str], stop: threading.Event) -> list[list[float]]:
    """Encodes the texts one at a time; a request its caller left stops before its next text."""
    vectors: list[list[float]] = []
    for text in texts:
        if stop.is_set():
            break
        vectors.extend(model.encode([text], normalize_embeddings=True, batch_size=1).tolist())
    return vectors


async def encode_requests() -> None:
    while True:
        request, result, stop = await pending.get()
        try:
            if result.done():
                continue
            vectors = await asyncio.get_running_loop().run_in_executor(
                encoder, encode, request.texts(), stop
            )
            if not result.done():
                result.set_result({"vectors": vectors})
        except Exception as failure:
            if not result.done():
                result.set_exception(failure)
        finally:
            pending.task_done()
            del request, result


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
                _, result, _ = pending.get_nowait()
                if not result.done():
                    result.set_exception(EncoderStopped())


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
    """Vectors for the inputs. A caller that disconnects frees its place at once, and its encode
    stops before the next text."""
    global admitted
    if admitted >= QUEUE_CAPACITY:
        return error(503, "ENCODER_BUSY", "Encoder queue is full.", retry=True)
    result = asyncio.get_running_loop().create_future()
    stop = threading.Event()
    admitted += 1

    def finished(_: asyncio.Future) -> None:
        global admitted
        admitted -= 1
        stop.set()

    result.add_done_callback(finished)
    pending.put_nowait((body, result, stop))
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
