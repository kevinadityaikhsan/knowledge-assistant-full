"""PDF storage in RustFS through the S3 API. Each document is stored once, as documents/<id>.pdf."""

import asyncio
import re
from collections.abc import AsyncIterator
from datetime import datetime

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from knowledge_assistant.settings import settings

s3 = boto3.client(
    "s3",
    endpoint_url=settings.s3_endpoint,
    aws_access_key_id=settings.s3_access_key,
    aws_secret_access_key=settings.s3_secret_key,
    region_name="us-east-1",
    config=Config(signature_version="s3v4", s3={"addressing_style": "path"}),
)
PDF_KEY = re.compile(r"documents/([0-9a-f]{24})\.pdf")


def pdf_key(document_id: str) -> str:
    return f"documents/{document_id}.pdf"


async def ensure_bucket() -> None:
    try:
        await asyncio.to_thread(s3.head_bucket, Bucket=settings.s3_bucket)
    except ClientError:
        await asyncio.to_thread(s3.create_bucket, Bucket=settings.s3_bucket)


async def put_pdf(document_id: str, data: bytes) -> None:
    await asyncio.to_thread(
        s3.put_object,
        Bucket=settings.s3_bucket,
        Key=pdf_key(document_id),
        Body=data,
        ContentType="application/pdf",
    )


async def get_pdf(document_id: str) -> bytes:
    response = await asyncio.to_thread(
        s3.get_object, Bucket=settings.s3_bucket, Key=pdf_key(document_id)
    )
    return await asyncio.to_thread(response["Body"].read)


async def delete_pdf(document_id: str) -> None:
    await asyncio.to_thread(s3.delete_object, Bucket=settings.s3_bucket, Key=pdf_key(document_id))


async def pdf_ids_before(cutoff: datetime) -> AsyncIterator[list[str]]:
    pages = iter(
        s3.get_paginator("list_objects_v2").paginate(
            Bucket=settings.s3_bucket, Prefix="documents/", PaginationConfig={"PageSize": 1000}
        )
    )
    while page := await asyncio.to_thread(next, pages, None):
        ids = [
            match[1]
            for item in page.get("Contents", [])
            if (match := PDF_KEY.fullmatch(item["Key"])) and item["LastModified"] < cutoff
        ]
        if ids:
            yield ids
