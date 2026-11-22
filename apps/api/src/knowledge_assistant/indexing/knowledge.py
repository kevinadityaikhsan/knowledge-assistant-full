"""A document's knowledge for the graph: checked mentions and facts, resolved to the space's
entities, with embeddings. Indexing and the graph rebuild both go through here."""

import uuid
from collections import Counter
from itertools import batched
from pathlib import PurePath

from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.indexing.extract import Extraction, check, group
from knowledge_assistant.indexing.resolve import embed_groups, resolve
from knowledge_assistant.knowledge.identity import entity_id
from knowledge_assistant.usage.tracker import UsageTracker


def context(document: dict) -> dict:
    """What the extractor knows about the document beyond the passage."""
    return {
        "title": PurePath(document["filename"]).stem,
        "description": document.get("summary") or "-",
    }


async def _embed_facts(facts: list[dict], titles: dict[str, str]) -> None:
    for batch in batched(facts, 8, strict=False):
        vectors = await embed(
            "document", [f["statement"] for f in batch], [titles[f["chunk_id"]] for f in batch]
        )
        for fact, vector in zip(batch, vectors, strict=True):
            fact["embedding"] = vector


async def build_knowledge(
    document: dict, chunks: list[dict], extractions: list[Extraction], tracker: UsageTracker
) -> dict:
    """Entities to create, mentions, facts, and counts of what was kept and rejected."""
    title = context(document)["title"]
    mentions: list[dict] = []
    facts: list[dict] = []
    rejected: Counter = Counter()
    for chunk, extraction in zip(chunks, extractions, strict=True):
        found, stated, dropped = check(chunk, extraction, title)
        mentions += found
        facts += stated
        rejected += dropped
    groups = group(mentions)
    await embed_groups(groups)
    ids = await resolve(document["space_id"], groups, tracker)
    for mention in mentions:
        mention["entity_id"] = ids[mention["key"]]
    for fact in facts:
        fact["id"] = uuid.uuid4().hex
        fact["subject"] = ids[fact["subject"]]
        fact["object"] = ids[fact["object"]] if fact["object"] else None
    titles = {c["id"]: f"{title} · {c['section']}" if c["section"] else title for c in chunks}
    await _embed_facts(facts, titles)
    entities = {
        ids[g["key"]]: {"id": ids[g["key"]], "name": g["name"], "type": g["type"]} for g in groups
    }
    return {
        "entities": list(entities.values()),
        "mentions": mentions,
        "facts": facts,
        "stats": {
            "entities": len(entities),
            "facts": len(facts),
            # Groups that joined another entity of the document or of the space.
            "merged": sum(
                1 for g in groups if ids[g["key"]] != entity_id(document["space_id"], g["key"])
            ),
            "rejected": dict(rejected),
        },
    }
