"""Document upload, list, review, activation, deletion and citation file links."""

import asyncio
import hashlib
import logging
import re
from contextlib import AsyncExitStack
from datetime import timedelta
from pathlib import PurePath
from typing import Annotated, Literal
from urllib.parse import quote

from botocore.exceptions import ClientError
from bson import ObjectId
from fastapi import APIRouter, Depends, Form, Query, Request, UploadFile
from fastapi.responses import JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field, StringConstraints
from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError
from starlette.types import Receive, Scope, Send

from knowledge_assistant.auth import rate_limit
from knowledge_assistant.auth.deps import AdminUser, CurrentUser
from knowledge_assistant.auth.tokens import file_token, read_file_token
from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.clients.storage import Kind
from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.documents.conversion import (
    check_format,
    clean_filename,
    filename_key,
    page_count,
    to_pdf,
)
from knowledge_assistant.documents.files import FILE_STATUSES, original_kind
from knowledge_assistant.documents.service import (
    actor,
    change_status,
    chosen_version,
    current_versions,
    document_view,
    finish_upload,
    get_document,
    get_visible_document,
    indexing_version,
    invalid_state,
    pending_uploads,
    refuse_copy,
    replacement_confirmation,
    retire,
    sync_search_state,
    version_conflict,
    visible_to,
)
from knowledge_assistant.documents.spreadsheets import FORMATS
from knowledge_assistant.lineage import activity, recorded
from knowledge_assistant.metrics import MAINTENANCE_FAILURES
from knowledge_assistant.settings import settings
from knowledge_assistant.shared.errors import ApiError, error_body
from knowledge_assistant.shared.pagination import Page
from knowledge_assistant.shared.time import iso, now
from knowledge_assistant.spaces.catalog import SpaceId, require_space
from knowledge_assistant.usage.pricing import zero_usage

router = APIRouter(tags=["documents"])
logger = logging.getLogger(__name__)

Status = Literal[
    "pending_review",
    "queued",
    "processing",
    "indexed",
    "inactive",
    "failed",
    "rejected",
    "replaced",
    "deleted",
]

# Each status lists in the order it is worked through: queues oldest first, the rest newest first.
ORDER = {
    "pending_review": ("uploaded_at", ASCENDING),
    "queued": ("processing.queued_at", ASCENDING),
    "processing": ("processing.queued_at", ASCENDING),
    "indexed": ("processing.finished_at", DESCENDING),
    "inactive": ("processing.finished_at", DESCENDING),
    "failed": ("processing.started_at", DESCENDING),
    "rejected": ("reviewed_at", DESCENDING),
    "replaced": ("replaced_at", DESCENDING),
    "deleted": ("deleted_at", DESCENDING),
}


class ApproveBody(BaseModel):
    replace_confirmed: bool = False
    replacement_ids: list[str] = Field(default_factory=list, max_length=100)


class RejectBody(BaseModel):
    note: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]


def _new_document(
    document_id: ObjectId,
    user: dict,
    space_id: str,
    filename: str,
    file_format: str,
    data: bytes,
    replaces: ObjectId | None,
) -> dict:
    return {
        "_id": document_id,
        "space_id": space_id,
        "filename": filename,
        "filename_key": filename_key(filename),
        "source_format": file_format,
        "size_bytes": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "page_count": 0,
        "status": "pending_review",
        "status_history": [],
        "uploaded_by": actor(user),
        "uploaded_at": now(),
        "reviewed_by": None,
        "reviewed_at": None,
        "review_note": None,
        "replaces": replaces,
        "replaced_by": None,
        "replaced_at": None,
        "replacement_ids": [],
        "search_revision": 0,
        "summary": None,
        "knowledge": None,
        "language": None,
        "questions": None,
        "changes": None,
        "processing": {
            "stage": None,
            "progress": None,
            "attempts": 0,
            "queued_at": None,
            "started_at": None,
            "finished_at": None,
            "duration_ms": None,
            "error": None,
            "round": 0,
        },
        "usage": zero_usage(),
        "deleted_at": None,
        "deleted_by": None,
    }


def _pages(pdf: bytes) -> int:
    pages = page_count(pdf)
    if pages > settings.max_pages:
        raise ApiError(
            422,
            "TOO_MANY_PAGES",
            f"The document has {pages} pages; the limit is {settings.max_pages}.",
            {"pages": pages, "max_pages": settings.max_pages},
        )
    return pages


async def _check_upload_slots(user: dict) -> None:
    # shortcut: slots are counted before conversion, so concurrent uploads need atomic reservations.
    if await pending_uploads(user["_id"]) >= settings.max_pending_uploads:
        raise ApiError(
            409,
            "UPLOAD_SLOTS_FULL",
            f"{settings.max_pending_uploads} of your uploads are waiting for review. "
            "Withdraw one or wait for an admin.",
            {"max_pending_uploads": settings.max_pending_uploads},
        )


@router.post("/documents", status_code=201)
async def upload(
    user: CurrentUser,
    file: UploadFile,
    space_id: Annotated[SpaceId, Form()],
    replaces: Annotated[str | None, Form()] = None,
) -> dict:
    await require_space(space_id)
    chosen = await chosen_version(replaces, space_id, user) if replaces else None
    if user["role"] != "admin":
        await _check_upload_slots(user)
    data = await file.read(settings.max_upload_bytes + 1)
    if len(data) > settings.max_upload_bytes:
        raise ApiError(
            413,
            "FILE_TOO_LARGE",
            "The file is larger than 20 MB.",
            {"max_bytes": settings.max_upload_bytes},
        )
    filename = clean_filename(file.filename or "document")
    file_format = check_format(filename, data)
    document_id = ObjectId()
    document = _new_document(document_id, user, space_id, filename, file_format, data, chosen)
    await refuse_copy(space_id, document["sha256"], user)
    pdf = None
    if file_format in FORMATS:
        # A workbook past the reader's cell limit is refused here, before it is stored.
        sheets = await asyncio.to_thread(spreadsheets.read, data, file_format)
        document["page_count"] = len(sheets)
    elif file_format == "pdf":
        pdf = data
        document["page_count"] = _pages(pdf)
    else:
        # The conversion is an activity, which the stored PDF it makes points to.
        async with recorded({"document": str(document_id)}, "convert") as ended:
            pdf = await to_pdf(filename, file_format, data)
            ended["agents"] = ["gotenberg"]
            document["pdf_activity"] = activity()
        document["page_count"] = _pages(pdf)
    # An upload that replaces a document, or whose name is being indexed, requires review.
    direct = (
        user["role"] == "admin"
        and not await current_versions(document)
        and not await indexing_version(space_id, document["filename_key"])
    )
    status = "queued" if direct else "pending_review"
    document["status"] = status
    document["status_history"] = [{"status": status, "at": now(), "by": actor(user), "note": None}]
    if direct:
        document |= {"reviewed_by": actor(user), "reviewed_at": now()}
        document["processing"]["queued_at"] = now()

    await documents.insert_one(
        {**document, "status": "uploading", "status_history": [], "upload_started_at": now()}
    )
    # What was received is held as received, a PDF upload as its PDF and a made PDF beside it.
    if file_format != "pdf":
        await storage.put_file(str(document_id), "source", data)
    if pdf is not None:
        await storage.put_file(str(document_id), "pdf", pdf)
    document = await _publish_upload(document)
    return await document_view(document, user)


async def _publish_upload(document: dict) -> dict:
    try:
        return await finish_upload(document)
    except DuplicateKeyError as error:
        if not version_conflict(error):
            raise
        document["status"] = "pending_review"
        document["reviewed_by"] = document["reviewed_at"] = None
        document["processing"]["queued_at"] = None
        document["status_history"][0]["status"] = "pending_review"
        return await finish_upload(document)


def _sort(statuses: list[str]) -> list[tuple[str, int]]:
    """The statuses' shared order, or newest upload first."""
    orders = {ORDER[status] for status in statuses}
    first = orders.pop() if len(orders) == 1 else ("uploaded_at", DESCENDING)
    return [first, ("_id", first[1])]


@router.get("/documents")
async def list_documents(
    user: CurrentUser,
    page: Annotated[Page, Depends()],
    space_id: SpaceId | None = None,
    status: Annotated[list[Status] | None, Query()] = None,
    mine: bool = False,
    q: Annotated[str | None, Query(max_length=100)] = None,
) -> dict:
    """Without `status`, every document the user may see except deleted ones."""
    query: dict = (
        {"status": {"$in": status}} if status else {"status": {"$nin": ["deleted", "uploading"]}}
    )
    if space_id:
        query["space_id"] = space_id
    if mine:
        query["uploaded_by.user_id"] = user["_id"]
    if q:
        query["filename"] = {"$regex": re.escape(q.strip()), "$options": "i"}
    query |= visible_to(user)
    total = await documents.count_documents(query)
    cursor = documents.find(query).sort(_sort(status or [])).skip(page.skip).limit(page.page_size)
    items = [await document_view(d, user) for d in await cursor.to_list()]
    return page.result(items, total)


@router.get("/documents/{document_id}")
async def read_document(document_id: str, user: CurrentUser) -> dict:
    return await document_view(await get_visible_document(document_id, user), user)


@router.post("/documents/{document_id}/approve")
async def approve(document_id: str, body: ApproveBody, admin: AdminUser) -> dict:
    document = await get_document(document_id)
    older = await current_versions(document)
    confirmed = body.replace_confirmed and {str(version["_id"]) for version in older} <= set(
        body.replacement_ids
    )
    if document["status"] == "pending_review" and older and not confirmed:
        raise replacement_confirmation(older)
    updated = await change_status(
        document,
        ("pending_review",),
        "queued",
        actor(admin),
        extra={
            "reviewed_by": actor(admin),
            "reviewed_at": now(),
            "processing.queued_at": now(),
            "replacement_ids": [version["_id"] for version in older],
        },
    )
    return await document_view(updated, admin)


@router.post("/documents/{document_id}/reject")
async def reject(document_id: str, body: RejectBody, admin: AdminUser) -> dict:
    document = await get_document(document_id)
    updated = await retire(
        document,
        ("pending_review",),
        "rejected",
        actor(admin),
        note=body.note,
        extra={"reviewed_by": actor(admin), "reviewed_at": now(), "review_note": body.note},
    )
    return await document_view(updated, admin)


@router.post("/documents/{document_id}/retry")
async def retry(document_id: str, admin: AdminUser) -> dict:
    document = await get_document(document_id)
    updated = await change_status(
        document,
        ("failed",),
        "queued",
        actor(admin),
        extra={
            # A retry is a new round whose attempts count from 1, and earlier runs stay recorded.
            "processing.attempts": 0,
            "processing.round": document["processing"]["round"] + 1,
            "processing.error": None,
            "processing.stopped": False,
            "processing.queued_at": now(),
        },
    )
    return await document_view(updated, admin)


async def _set_active(document_id: str, admin: dict, active: bool) -> dict:
    document = await get_document(document_id)
    current, target = ("inactive", "indexed") if active else ("indexed", "inactive")
    if document["status"] != current:
        raise invalid_state(document)
    updated = await change_status(
        document,
        (current,),
        target,
        actor(admin),
        extra={"search_sync_pending": True},
        increments={"search_revision": 1},
    )
    try:
        await sync_search_state(updated["_id"])
    except Exception as error:
        logger.exception("Search synchronization for %s remains pending", document_id)
        MAINTENANCE_FAILURES.labels("search_sync").inc()
        raise ApiError(
            503,
            "SEARCH_SYNC_PENDING",
            "The document state is saved. Search synchronization will retry automatically.",
        ) from error
    return await document_view(await get_document(document_id), admin)


@router.post("/documents/{document_id}/deactivate")
async def deactivate(document_id: str, admin: AdminUser) -> dict:
    """Keeps an indexed document out of answers and the graph view while its knowledge stays."""
    return await _set_active(document_id, admin, active=False)


@router.post("/documents/{document_id}/activate")
async def activate(document_id: str, admin: AdminUser) -> dict:
    return await _set_active(document_id, admin, active=True)


@router.delete("/documents/{document_id}", status_code=204)
async def delete(document_id: str, user: CurrentUser) -> None:
    """Deletes any document for an admin, or withdraws an uploader's own while in review."""
    document = await get_visible_document(document_id, user)
    if user["role"] == "admin":
        allowed = ("pending_review", "queued", "indexed", "inactive", "failed")
    elif document["uploaded_by"]["user_id"] == user["_id"]:
        allowed = ("pending_review",)
    else:
        raise ApiError(403, "FORBIDDEN", "Only admins can delete other users' documents.")
    await retire(
        document,
        allowed,
        "deleted",
        actor(user),
        extra={"deleted_at": now(), "deleted_by": actor(user)},
    )


@router.get("/documents/{document_id}/file-link")
async def file_link(
    document_id: str, user: CurrentUser, page: Annotated[int, Query(ge=1)] = 1
) -> dict:
    await rate_limit.hit("file_link", str(user["_id"]), 60, 60)
    document = await get_visible_document(document_id, user)
    if document["status"] == "replaced":
        raise ApiError(
            410,
            "DOCUMENT_REPLACED",
            "This document was replaced by a newer version.",
            {"replaced_by": str(document["replaced_by"])},
        )
    if document["status"] not in FILE_STATUSES:
        raise ApiError(410, "DOCUMENT_DELETED", "This document was deleted.")
    if document["source_format"] in FORMATS:
        raise ApiError(422, "NO_PDF", "A spreadsheet is kept as its original and has no PDF.")
    expires = now() + timedelta(minutes=settings.file_link_minutes)
    return {
        "url": f"/api/v1/files/{file_token(document_id)}#page={page}",
        "expires_at": iso(expires),
    }


class DocumentFileResponse(StreamingResponse):
    def __init__(
        self, document_id: str, headers: dict[str, str], kind: Kind, media_type: str
    ) -> None:
        self.document_id = document_id
        self.kind = kind
        super().__init__((), media_type=media_type, headers=headers)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Streams the stored file, or answers 410 when it was removed since the link was issued."""
        async with AsyncExitStack() as stack:
            try:
                source = await stack.enter_async_context(
                    storage.open_file(self.document_id, self.kind)
                )
            except ClientError as error:
                if error.response.get("Error", {}).get("Code") not in ("NoSuchKey", "404"):
                    raise
                body = error_body("FILE_UNAVAILABLE", "The file is no longer available.")
                await JSONResponse(body, 410)(scope, receive, send)
                return
            self.headers["Content-Length"] = str(source["ContentLength"])
            self.body_iterator = storage.file_chunks(source["Body"])
            await super().__call__(scope, receive, send)


@router.get("/documents/{document_id}/source")
async def original_file(document_id: str, user: CurrentUser) -> Response:
    await rate_limit.hit("file_link", str(user["_id"]), 60, 60)
    document = await get_visible_document(document_id, user)
    if document["status"] not in FILE_STATUSES:
        raise ApiError(410, "SOURCE_UNAVAILABLE", "The original file is unavailable.")
    return DocumentFileResponse(
        str(document["_id"]),
        {
            "Content-Disposition": f"attachment; filename*=UTF-8''{quote(document['filename'])}",
            "Cache-Control": "private, no-store",
        },
        # The original is downloaded as the file it was, whatever its format.
        kind=original_kind(document),
        media_type="application/octet-stream",
    )


@router.get("/files/{token}")
async def open_file(token: str, request: Request) -> Response:
    await rate_limit.hit("file_link", f"client:{rate_limit.client(request)}", 120, 60)
    document = await get_document(read_file_token(token))
    if document["status"] not in FILE_STATUSES:
        raise ApiError(410, "DOCUMENT_DELETED", "This document was deleted.")
    name = quote(f"{PurePath(document['filename']).stem}.pdf")
    return DocumentFileResponse(
        str(document["_id"]),
        headers={
            "Content-Disposition": f"inline; filename*=UTF-8''{name}",
            "Cache-Control": "private, max-age=300",
        },
        kind="pdf",
        media_type="application/pdf",
    )
