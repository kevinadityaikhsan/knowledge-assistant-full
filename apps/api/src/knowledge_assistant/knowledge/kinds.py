"""The kind joins in effect in a space: those its published documents made, the first standing."""

from knowledge_assistant.clients.mongo import documents


async def kind_joins(space_id: str) -> dict[str, str]:
    """Each kind's identity key and the label of the kind it joins, from published documents."""
    found: dict[str, str] = {}
    published = documents.find(
        {"space_id": space_id, "status": "indexed", "kind_joins": {"$exists": True}},
        {"kind_joins": 1},
    ).sort("processing.finished_at", 1)
    async for document in published:
        for join in document["kind_joins"]:
            found.setdefault(join["key"], join["label"])
    return found
