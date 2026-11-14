"""Embedding service: EmbeddingGemma 2 text encoder on CPU.

Queries use the search-query prompt; documents use the "title: ... | text: ..." format, both as
recommended by the model card. Vectors are L2-normalized, 768 dimensions.
"""

import asyncio
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, suppress
from functools import partial
from typing import Literal, Self

import torch
from fastapi import FastAPI
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from pydantic import BaseModel, Field, model_validator
from sentence_transformers import SentenceTransformer

MODEL_ID = "google/embeddinggemma-2"
MODEL_REVISION = "f9972ac22e696a105c482202646979e33e4b5a1e"
QUERY_PROMPT = "task: search result | query: "
QUEUE_CAPACITY = 8

model: SentenceTransformer | None = None
encoder: ThreadPoolExecutor | None = None


class EmbedRequest(BaseModel):
    type: Literal["query", "document"]
    inputs: list[str] = Field(min_length=1, max_length=64)
    titles: list[str | None] | None = None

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


pending: asyncio.Queue[tuple[EmbedRequest, asyncio.Future[dict]]] = asyncio.Queue(
    maxsize=QUEUE_CAPACITY
)


async def encode_requests() -> None:
    while True:
        request, result = await pending.get()
        try:
            if result.cancelled():
                continue
            vectors = await asyncio.get_running_loop().run_in_executor(
                encoder,
                partial(model.encode, request.texts(), normalize_embeddings=True, batch_size=1),
            )
            if not result.done():
                result.set_result({"vectors": vectors.tolist()})
        except Exception as error:
            if not result.done():
                result.set_exception(error)
        finally:
            pending.task_done()
            del request, result


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    global model, encoder
    # Disable vision and audio components to keep the CPU runtime limited to text embeddings.
    model = SentenceTransformer(
        MODEL_ID,
        revision=MODEL_REVISION,
        device="cpu",
        config_kwargs={"vision_config": None, "audio_config": None},
        model_kwargs={"torch_dtype": torch.float32},
    )
    # Cancelling a request does not stop an encode; one worker prevents overlapping CPU calls.
    with ThreadPoolExecutor(max_workers=1, thread_name_prefix="encoder") as encoder:
        consumer = asyncio.create_task(encode_requests())
        try:
            yield
        finally:
            consumer.cancel()
            with suppress(asyncio.CancelledError):
                await consumer


app = FastAPI(title="Knowledge Assistant embedding", lifespan=lifespan)
Instrumentator(excluded_handlers=["/metrics", "/health"]).instrument(app).expose(
    app, include_in_schema=False
)


@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "model": MODEL_ID,
        "queued_requests": pending.qsize(),
        "queue_capacity": QUEUE_CAPACITY,
    }


@app.post("/embed", response_model=None)
async def embed(request: EmbedRequest) -> dict | JSONResponse:
    result = asyncio.get_running_loop().create_future()
    try:
        pending.put_nowait((request, result))
    except asyncio.QueueFull:
        return JSONResponse(
            {
                "error": {
                    "code": "ENCODER_BUSY",
                    "message": "Encoder queue is full.",
                    "details": None,
                }
            },
            status_code=503,
            headers={"Retry-After": "1"},
        )
    return await result
