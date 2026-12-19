"""Active documents as sources for questions about which documents exist, ranked by topic."""

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.spreadsheets import FORMATS
from knowledge_assistant.retrieval.search import candidates
from knowledge_assistant.shared.time import JAKARTA
from knowledge_assistant.spaces.catalog import space_catalog

LIST_LIMIT = 40
TOPIC_LIMIT = 8
# The best passages for a topic, whose documents the catalog lists.
TOPIC_PASSAGES = 12


def card(document: dict, names: dict[str, str]) -> dict:
    indexed = document["processing"]["finished_at"].astimezone(JAKARTA).strftime("%d %b %Y")
    space_name = names.get(document["space_id"], document["space_id"])
    summary = document["summary"] or ""
    unit = "worksheets" if document["source_format"] in FORMATS else "pages"
    facts = (
        f"{space_name} · {document['source_format'].upper()} · "
        f"{document['page_count']} {unit} · indexed {indexed}"
    )
    return {
        "chunk_id": None,
        "document_id": str(document["_id"]),
        "space_id": document["space_id"],
        "filename": document["filename"],
        "page_start": 1,
        "page_end": 1,
        "section": None,
        "summary": summary,
        "text": f"{facts}\n{summary}".strip(),
    }


async def space_counts() -> dict[str, int]:
    """Active documents per space, every space included."""
    pipeline = [
        {"$match": {"status": "indexed"}},
        {"$group": {"_id": "$space_id", "n": {"$sum": 1}}},
    ]
    found = {row["_id"]: row["n"] async for row in await documents.aggregate(pipeline)}
    return {space_id: found.get(space_id, 0) for space_id in await space_catalog()}


async def catalog_sources(
    topic: str, space_ids: list[str], document_ids: list[str] | None = None
) -> list[dict]:
    names = {key: entry["name"] for key, entry in (await space_catalog()).items()}
    if document_ids:
        query = {
            "_id": {"$in": [ObjectId(i) for i in document_ids]},
            "status": "indexed",
            "space_id": {"$in": space_ids},
        }
        return [card(document, names) for document in await documents.find(query).to_list()]
    if not topic.strip():
        query = {"status": "indexed", "space_id": {"$in": space_ids}}
        cursor = documents.find(query).sort([("space_id", 1), ("filename", 1)]).limit(LIST_LIMIT)
        return [card(document, names) for document in await cursor.to_list()]
    chunks = (await candidates(topic, space_ids))[:TOPIC_PASSAGES]
    ranked = list(dict.fromkeys(chunk["document_id"] for chunk in chunks))[:TOPIC_LIMIT]
    query = {"_id": {"$in": [ObjectId(i) for i in ranked]}, "status": "indexed"}
    found = {str(document["_id"]): document async for document in documents.find(query)}
    return [card(found[document_id], names) for document_id in ranked if document_id in found]
