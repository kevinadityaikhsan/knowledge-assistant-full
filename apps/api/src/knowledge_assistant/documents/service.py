"""Document records: status changes, same-name versions, and retiring a document."""

import logging
from datetime import timedelta

from bson import ObjectId
from bson.errors import InvalidId
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.mongo import conflicts, documents
from knowledge_assistant.documents.views import document_out, document_ref
from knowledge_assistant.knowledge.graph_store import remove_document, set_searchable
from knowledge_assistant.shared.errors import ApiError, not_found
from knowledge_assistant.shared.time import now

logger = logging.getLogger(__name__)

WORKER = {"user_id": None, "name": "worker"}
PDF_STATUSES = ("pending_review", "queued", "processing", "indexed", "inactive", "failed")
# Indexed documents, searchable or not; a new version with the same name replaces them.
KNOWLEDGE_STATUSES = ("indexed", "inactive")
# Documents whose graph data is in use or being written.
GRAPH_STATUSES = ("processing", *KNOWLEDGE_STATUSES)
# Every user sees these; the rest of an upload's life is for its uploader and the admins.
SHARED_STATUSES = (*KNOWLEDGE_STATUSES, "replaced")


def actor(user: dict) -> dict:
    return {"user_id": user["_id"], "name": user["name"]}


def can_see(user: dict, document: dict) -> bool:
    return document["status"] != "uploading" and (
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
    if document is None or document["status"] == "uploading":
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


async def indexing_version(space_id: str, key: str) -> bool:
    return (
        await documents.find_one(
            {
                "space_id": space_id,
                "filename_key": key,
                "status": {"$in": ["queued", "processing"]},
            },
            {"_id": 1},
        )
        is not None
    )


def version_conflict(error: DuplicateKeyError) -> bool:
    return (error.details or {}).get("keyPattern") == {"space_id": 1, "filename_key": 1}


def replacement_confirmation(older: list[dict]) -> ApiError:
    return ApiError(
        409,
        "REPLACE_CONFIRMATION_REQUIRED",
        "Confirm replacement of the current version before indexing.",
        {"replaces": [document_ref(d) for d in older]},
    )


async def confirmed_versions(document: dict) -> list[dict]:
    older = await indexed_versions(document["space_id"], document["filename_key"], document["_id"])
    confirmed = set(document.get("replacement_ids", []))
    if any(version["_id"] not in confirmed for version in older):
        raise replacement_confirmation(older)
    return older


async def finish_upload(document: dict) -> dict:
    """Publishes a stored upload's record, unless its reservation expired meanwhile."""
    stored = await documents.find_one_and_update(
        {"_id": document["_id"], "status": "uploading"},
        {
            "$set": {key: value for key, value in document.items() if key != "_id"},
            "$unset": {"upload_started_at": ""},
        },
        return_document=ReturnDocument.AFTER,
    )
    if stored is None:
        raise ApiError(409, "INVALID_STATE", "The upload expired. Try uploading the file again.")
    return stored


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
    replaced = documents.find(
        {"replaced_by": document["_id"]},
        {"filename": 1, "status": 1, "uploaded_by": 1, "processing.finished_at": 1},
    ).sort("replaced_at", -1)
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
    increments: dict | None = None,
) -> dict:
    """Moves a document to `status` only if it is still in one of `allowed_from`."""
    history = {"status": status, "at": now(), "by": by, "note": note}
    update = {"$set": {"status": status, **(extra or {})}, "$push": {"status_history": history}}
    if increments:
        update["$inc"] = increments
    try:
        updated = await documents.find_one_and_update(
            {"_id": document["_id"], "status": {"$in": list(allowed_from)}},
            update,
            return_document=ReturnDocument.AFTER,
        )
    except DuplicateKeyError as error:
        if not version_conflict(error):
            raise
        raise ApiError(
            409,
            "DOCUMENT_VERSION_IN_PROGRESS",
            "Another version of this document is queued or processing. Wait for it to finish.",
        ) from error
    if updated is None:
        raise invalid_state(document)
    return updated


async def sync_search_state(document_id: ObjectId) -> None:
    document = await get_document(str(document_id))
    if document["status"] not in KNOWLEDGE_STATUSES:
        return
    revision = document.get("search_revision", 0)
    await set_searchable(str(document_id), document["status"] == "indexed", revision)
    await documents.update_one(
        {"_id": document_id, "status": document["status"], "search_revision": revision},
        {"$unset": {"search_sync_pending": ""}},
    )


async def retire(
    document: dict,
    allowed_from: tuple[str, ...],
    status: str,
    by: dict,
    note: str | None = None,
    extra: dict | None = None,
) -> dict:
    """Moves a document to a final status, then removes graph data and files; the record stays.
    A removal that fails stays marked, and the worker finishes it."""
    marked = {**(extra or {}), "cleanup_pending": True, "search_sync_pending": False}
    updated = await change_status(document, allowed_from, status, by, note, marked)
    try:
        await clean_up(document["_id"])
    except Exception:
        logger.exception("Removing what %s left failed; the worker retries it", document["_id"])
    return updated


async def clean_orphaned_uploads() -> None:
    """Expire unfinished reservations and remove unowned or retired files older than one hour."""
    cutoff = now() - timedelta(hours=1)
    await documents.update_many(
        {"status": "uploading", "upload_started_at": {"$lt": cutoff}},
        {
            "$set": {"status": "deleted", "deleted_at": now(), "cleanup_pending": True},
            "$push": {
                "status_history": {
                    "status": "deleted",
                    "at": now(),
                    "by": WORKER,
                    "note": "The upload did not finish within one hour.",
                }
            },
        },
    )
    async for ids in storage.artifact_ids_before(cutoff):
        found = documents.find(
            {
                "_id": {"$in": [ObjectId(value) for value in ids]},
                "status": {"$in": [*PDF_STATUSES, "uploading"]},
            },
            {"_id": 1},
        )
        retained = {str(document["_id"]) async for document in found}
        for document_id in ids:
            if document_id not in retained:
                await storage.delete_artifacts(document_id)


async def clean_up(document_id: ObjectId) -> None:
    """Removes a retired document's graph data, files and conflicts, which is safe to repeat."""
    await remove_document(str(document_id))
    await storage.delete_artifacts(str(document_id))
    await conflicts.delete_many({"document_ids": str(document_id)})
    await documents.update_one(
        {"_id": document_id},
        {"$unset": {"cleanup_pending": "", "graph_cleanup_pending": "", "tables": ""}},
    )


async def clean_graph(document_id: ObjectId) -> None:
    """Removes the graph data and conflicts that an unfinished indexing attempt left; the files
    stay for a retry. Callers mark the document `graph_cleanup_pending` first, so a failure is
    retried."""
    await remove_document(str(document_id))
    await conflicts.delete_many({"document_ids": str(document_id)})
    await documents.update_one({"_id": document_id}, {"$unset": {"graph_cleanup_pending": ""}})
