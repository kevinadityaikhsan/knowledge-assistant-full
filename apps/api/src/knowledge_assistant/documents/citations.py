"""How answers cite documents, with each cited document's status."""

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.shared.html import printed

# What a worksheet citation adds: the sheet, its cell range and the cells a query read.
SHEET_KEYS = ("worksheet", "cell_range", "cells")
SNIPPET_CHARS = 200


def citation(n: int, source: dict) -> dict:
    """The numbered source as an answer cites it, with the sheet cells it names, if any."""
    sheet = {key: source[key] for key in ("worksheet", "cell_range") if source.get(key)}
    if sheet and source.get("cells") is not None:
        sheet["cells"] = source["cells"]
    return {
        "n": n,
        "document_id": source["document_id"],
        "filename": source["filename"],
        "page_start": source["page_start"],
        "page_end": source["page_end"],
        "chunk_id": source["chunk_id"],
        "snippet": printed(source["text"])[:SNIPPET_CHARS],
        # A passage that holds what nothing confirmed tells its reader which proven words those are.
        "unconfirmed": bool(source.get("unconfirmed")),
        **sheet,
    }


def citation_out(citation: dict, statuses: dict[str, str]) -> dict:
    return {
        "n": citation["n"],
        "document_id": citation["document_id"],
        "filename": citation["filename"],
        "page_start": citation["page_start"],
        "page_end": citation["page_end"],
        "snippet": citation["snippet"],
        # A cited document no longer stored was deleted since the answer cited it.
        "document_status": statuses.get(citation["document_id"], "deleted"),
        "unconfirmed": citation["unconfirmed"],
        # An empty cell list stays, since it says a query read more than its reference can name.
        **{key: citation[key] for key in SHEET_KEYS if citation.get(key) is not None},
    }


async def document_statuses(found: list[dict]) -> dict[str, str]:
    """The status of every document the answers in `found` cite."""
    ids = {c["document_id"] for m in found for c in m.get("citations", [])}
    if not ids:
        return {}
    cursor = documents.find({"_id": {"$in": [ObjectId(i) for i in ids]}}, {"status": 1})
    return {str(d["_id"]): d["status"] for d in await cursor.to_list()}
