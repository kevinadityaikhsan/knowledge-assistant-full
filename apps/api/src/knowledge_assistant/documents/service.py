"""Document records: status changes, same-name versions, and retiring a document."""

import logging

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.views import document_out, document_ref
from knowledge_assistant.indexing.graph_store import remove_document
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import now

logger = logging.getLogger(__name__)

WORKER = {"user_id": None, "name": "worker"}
PDF_STATUSES = ("pending_review", "queued", "processing", "indexed", "inactive", "failed")
# Indexed documents, searchable or not; a new version with the same name replaces them.
KNOWLEDGE_STATUSES = ("indexed", "inactive")
# Every user sees these; the rest of an upload's life is for its uploader and the admins.
SHARED_STATUSES = (*KNOWLEDGE_STATUSES, "replaced")


def actor(user: dict) -> dict:
    return {"user_id": user["_id"], "name": user["name"]}


def can_see(user: dict, document: dict) -> bool:
    return (
        user["role"] == "admin"
        or document["status"] in SHARED_STATUSES
        or document["uploaded_by"]["user_id"] == user["_id"]
    )


def visible_to(user: dict) -> dict:
    """The documents a user may see, as a query: admins see all, others the shared and their own."""
    if user["role"] == "admin":
        return {}
    return {"$or": [{"status": {"$in": SHARED_STATUSES}}, {"uploaded_by.user_id": user["_id"]}]}


async def get_visible_document(document_id: str, user: dict) -> dict:
    """A document the user may see; another user's unshared upload is not found."""
    document = await get_document(document_id)
    if not can_see(user, document):
        raise not_found()
    return document


async def get_document(document_id: str) -> dict:
    try:
        document = await documents.find_one({"_id": ObjectId(document_id)})
    except InvalidId:
        document = None
    if document is None:
        raise not_found()
    return document


async def indexed_versions(space_id: str, key: str, exclude: ObjectId | None = None) -> list[dict]:
    query: dict = {
        "space_id": space_id,
        "filename_key": key,
        "status": {"$in": list(KNOWLEDGE_STATUSES)},
    }
    if exclude is not None:
        query["_id"] = {"$ne": exclude}
    return await documents.find(query).to_list()


async def pending_uploads(user_id: ObjectId) -> int:
    return await documents.count_documents(
        {"uploaded_by.user_id": user_id, "status": "pending_review"}
    )


async def document_view(document: dict, viewer: dict) -> dict:
    would_replace: list[dict] = []
    queue_position = None
    if document["status"] in ("pending_review", "queued"):
        found = await indexed_versions(
            document["space_id"], document["filename_key"], exclude=document["_id"]
        )
        would_replace = [document_ref(d) for d in found]
    if document["status"] == "queued":
        ahead = await documents.count_documents(
            {
                "status": "queued",
                "processing.queued_at": {"$lt": document["processing"]["queued_at"]},
            }
        )
        queue_position = ahead + 1
    out = document_out(document, viewer, would_replace, queue_position)
    replaced = documents.find({"replaced_by": document["_id"]}).sort("replaced_at", -1)
    out["previous_versions"] = [document_ref(d) for d in await replaced.to_list()]
    return out


def invalid_state(document: dict) -> ApiError:
    return ApiError(
        409,
        "INVALID_STATE",
        f"Not allowed while the document is {document['status']}.",
        {"status": document["status"]},
    )


async def change_status(
    document: dict,
    allowed_from: tuple[str, ...],
    status: str,
    by: dict,
    note: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Moves a document to `status` only if it is still in one of `allowed_from`."""
    history = {"status": status, "at": now(), "by": by, "note": note}
    updated = await documents.find_one_and_update(
        {"_id": document["_id"], "status": {"$in": list(allowed_from)}},
        {"$set": {"status": status, **(extra or {})}, "$push": {"status_history": history}},
        return_document=ReturnDocument.AFTER,
    )
    if updated is None:
        raise invalid_state(document)
    return updated


async def retire(
    document: dict,
    allowed_from: tuple[str, ...],
    status: str,
    by: dict,
    note: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Moves a document to a final status, then removes its graph data and PDF; the record stays.
    A removal that fails stays marked, and the worker finishes it."""
    marked = {**(extra or {}), "cleanup_pending": True}
    updated = await change_status(document, allowed_from, status, by, note, marked)
    try:
        await clean_up(document["_id"])
    except Exception:
        logger.exception("Removing what %s left failed; the worker retries it", document["_id"])
    return updated


async def clean_up(document_id: ObjectId) -> None:
    """Removes a retired document's graph data and PDF, which is safe to repeat."""
    await remove_document(str(document_id))
    await storage.delete_pdf(str(document_id))
    await documents.update_one({"_id": document_id}, {"$unset": {"cleanup_pending": ""}})
