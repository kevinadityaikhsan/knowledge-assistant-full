"""Document PDFs and original spreadsheets in RustFS through the S3 API."""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Literal, get_args

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError
from botocore.response import StreamingBody

from knowledge_assistant.settings import settings

s3 = boto3.client(
    "s3",
    endpoint_url=settings.s3_endpoint,
    aws_access_key_id=settings.s3_access_key,
    aws_secret_access_key=settings.s3_secret_key,
    region_name="us-east-1",
    config=Config(
        signature_version="s3v4",
        s3={"addressing_style": "path"},
        connect_timeout=5,
        read_timeout=60,
        retries={"mode": "standard", "max_attempts": 3},
    ),
)
# A document's files: its PDF, its original upload, and its spreadsheet tables.
Kind = Literal["pdf", "source", "tables"]
KINDS: tuple[Kind, ...] = get_args(Kind)
DOCUMENT_KEY = re.compile(rf"documents/([0-9a-f]{{24}})\.(?:{'|'.join(KINDS)})")
CONTENT_TYPES = {"pdf": "application/pdf"}


def key(document_id: str, kind: Kind) -> str:
    return f"documents/{document_id}.{kind}"


async def ensure_bucket() -> None:
    try:
        await asyncio.to_thread(s3.head_bucket, Bucket=settings.s3_bucket)
    except ClientError:
        await asyncio.to_thread(s3.create_bucket, Bucket=settings.s3_bucket)


async def put_file(document_id: str, kind: Kind, data: bytes) -> None:
    """Stores one of a document's files; the tables file is one DuckDB database."""
    await asyncio.to_thread(
        s3.put_object,
        Bucket=settings.s3_bucket,
        Key=key(document_id, kind),
        Body=data,
        ContentType=CONTENT_TYPES.get(kind, "application/octet-stream"),
    )


async def get_file(document_id: str, kind: Kind) -> bytes:
    async with open_file(document_id, kind) as response:
        return await asyncio.to_thread(response["Body"].read)


@asynccontextmanager
async def open_file(document_id: str, kind: Kind) -> AsyncIterator[dict]:
    """The stored file's response, whose body is closed on exit and also when the open is
    cancelled."""
    opening = asyncio.create_task(
        asyncio.to_thread(s3.get_object, Bucket=settings.s3_bucket, Key=key(document_id, kind))
    )
    try:
        response = await asyncio.shield(opening)
    except asyncio.CancelledError:

        def close_opened(task: asyncio.Task) -> None:
            if not task.cancelled() and task.exception() is None:
                task.result()["Body"].close()

        opening.add_done_callback(close_opened)
        raise
    try:
        yield response
    finally:
        await asyncio.shield(asyncio.to_thread(response["Body"].close))


async def file_chunks(body: StreamingBody) -> AsyncIterator[bytes]:
    while chunk := await asyncio.to_thread(body.read, 1024 * 1024):
        yield chunk


async def delete_artifacts(document_id: str) -> None:
    for kind in KINDS:
        await asyncio.to_thread(
            s3.delete_object, Bucket=settings.s3_bucket, Key=key(document_id, kind)
        )


async def artifact_ids_before(cutoff: datetime) -> AsyncIterator[list[str]]:
    pages = iter(
        s3.get_paginator("list_objects_v2").paginate(
            Bucket=settings.s3_bucket, Prefix="documents/", PaginationConfig={"PageSize": 1000}
        )
    )
    while page := await asyncio.to_thread(next, pages, None):
        ids = {
            match[1]
            for item in page.get("Contents", [])
            if (match := DOCUMENT_KEY.fullmatch(item["Key"])) and item["LastModified"] < cutoff
        }
        if ids:
            yield sorted(ids)
