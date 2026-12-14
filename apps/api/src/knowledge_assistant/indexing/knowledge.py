"""A document's checked mentions and facts, resolved to the space's entities with embeddings."""

import uuid
from collections import Counter
from pathlib import PurePath

from knowledge_assistant.clients.embedding import embed
from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.indexing.extract import Extraction, check, group, preceding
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
    vectors = await embed(
        "document", [f["statement"] for f in facts], [titles[f["chunk_id"]] for f in facts]
    )
    for fact, vector in zip(facts, vectors, strict=True):
        fact["embedding"] = vector


async def build_knowledge(
    document: dict, chunks: list[dict], extractions: list[Extraction], tracker: UsageTracker
) -> dict:
    """Entities to create, mentions, facts, and counts of what was kept and rejected."""
    title, about = context(document).values()
    mentions: list[dict] = []
    facts: list[dict] = []
    rejected: Counter = Counter()
    for chunk, extraction, before in zip(chunks, extractions, preceding(chunks), strict=True):
        found, stated, dropped = check(chunk, extraction, about, before)
        mentions += found
        facts += stated
        rejected += dropped
    groups = group(mentions)
    await embed_groups(groups)
    titles = {c["id"]: f"{title} · {c['section']}" if c["section"] else title for c in chunks}
    # Facts embed on the encoder while resolution waits on the graph and the decision model.
    ids, _ = await gather_calls(
        [resolve(document["space_id"], groups, tracker), _embed_facts(facts, titles)]
    )
    for mention in mentions:
        mention["entity_id"] = ids[mention["key"]]
    for fact in facts:
        fact["id"] = uuid.uuid4().hex
        fact["subject"] = ids[fact["subject"]]
        fact["object"] = ids[fact["object"]] if fact["object"] else None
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
