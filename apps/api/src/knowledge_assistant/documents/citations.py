"""How answers cite documents, with each cited document's current status."""

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents

# What a worksheet citation adds: the sheet, its cell range and the cells a query read.
SHEET_KEYS = ("worksheet", "cell_range", "cells")


def citation_out(citation: dict, document_status: str = "indexed") -> dict:
    return {
        "n": citation["n"],
        "document_id": citation["document_id"],
        "filename": citation["filename"],
        "page_start": citation["page_start"],
        "page_end": citation["page_end"],
        "snippet": citation["snippet"],
        "document_status": document_status,
        # An empty cell list stays, since it says a query read more than its reference can name.
        **{key: citation[key] for key in SHEET_KEYS if citation.get(key) is not None},
    }


async def document_statuses(found: list[dict]) -> dict[str, str]:
    """The current status of every document the answers in `found` cite."""
    ids = {c["document_id"] for m in found for c in m.get("citations", [])}
    if not ids:
        return {}
    cursor = documents.find({"_id": {"$in": [ObjectId(i) for i in ids]}}, {"status": 1})
    return {str(d["_id"]): d["status"] for d in await cursor.to_list()}
