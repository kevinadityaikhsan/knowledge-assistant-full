"""Document representations, whose cost fields go only to the uploader and admins."""

from knowledge_assistant.documents.files import FILE_STATUSES
from knowledge_assistant.shared.time import iso
from knowledge_assistant.usage.pricing import usage_out

COST_FIELDS = ("input_tokens", "output_tokens", "cost_usd")


def actor_out(actor: dict | None) -> dict | None:
    if actor is None:
        return None
    user_id = actor["user_id"]
    return {"user_id": str(user_id) if user_id else None, "name": actor["name"]}


def can_see_cost(document: dict, viewer: dict) -> bool:
    return viewer["role"] == "admin" or document["uploaded_by"]["user_id"] == viewer["_id"]


def document_ref(document: dict) -> dict:
    return {
        "id": str(document["_id"]),
        "filename": document["filename"],
        "status": document["status"],
        "uploaded_by": actor_out(document["uploaded_by"]),
        "indexed_at": iso(document["processing"]["finished_at"]),
    }


def _changes_out(changes: dict | None) -> dict | None:
    """What changed since the version this document replaced, when it replaced one."""
    if not changes:
        return None
    previous = changes["previous"]
    return {
        **changes,
        "previous": {**previous, "indexed_at": iso(previous["indexed_at"])},
        "compared_at": iso(changes["compared_at"]),
    }


def _processing_out(
    processing: dict, runs: list[dict], with_cost: bool, queue_position: int | None
) -> dict:
    stages = []
    for stage in runs:
        entry = {
            "name": stage["name"],
            "attempt": stage["attempt"],
            "started_at": iso(stage["started_at"]),
            "duration_ms": stage["duration_ms"],
            "error": stage.get("error"),
            # A stage stores the answers it refused only where it refused one.
            "refused": stage.get("refused", []),
        }
        if with_cost:
            entry |= {field: stage[field] for field in COST_FIELDS}
        stages.append(entry)
    return {
        "stage": processing["stage"],
        "progress": processing["progress"],
        "queue_position": queue_position,
        "attempts": processing["attempts"],
        "queued_at": iso(processing["queued_at"]),
        "started_at": iso(processing["started_at"]),
        "finished_at": iso(processing["finished_at"]),
        "duration_ms": processing["duration_ms"],
        "error": processing["error"],
        "stages": stages,
    }


def document_out(
    document: dict,
    viewer: dict,
    would_replace: list[dict],
    queue_position: int | None,
    runs: list[dict],
) -> dict:
    with_cost = can_see_cost(document, viewer)
    out = {
        "id": str(document["_id"]),
        "space_id": document["space_id"],
        "filename": document["filename"],
        "source_format": document["source_format"],
        # The file as received is held for every upload while the document keeps its files.
        "original_available": document["status"] in FILE_STATUSES,
        "size_bytes": document["size_bytes"],
        "page_count": document["page_count"],
        "summary": document["summary"],
        "knowledge": document["knowledge"],
        "language": document.get("language"),
        "questions": document.get("questions"),
        "changes": _changes_out(document.get("changes")),
        "status": document["status"],
        "status_history": [
            {**entry, "at": iso(entry["at"]), "by": actor_out(entry["by"])}
            for entry in document["status_history"]
        ],
        "uploaded_by": actor_out(document["uploaded_by"]),
        "uploaded_at": iso(document["uploaded_at"]),
        "reviewed_by": actor_out(document["reviewed_by"]),
        "reviewed_at": iso(document["reviewed_at"]),
        "review_note": document["review_note"],
        "replaced_by": str(document["replaced_by"]) if document["replaced_by"] else None,
        "replaced_at": iso(document["replaced_at"]),
        "would_replace": would_replace,
        "processing": _processing_out(document["processing"], runs, with_cost, queue_position),
    }
    if with_cost:
        out["usage"] = usage_out(document["usage"])
    return out
