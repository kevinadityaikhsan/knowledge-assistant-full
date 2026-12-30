"""A document's checked mentions and facts, resolved to the space's entities with embeddings."""

import uuid
from pathlib import PurePath

from knowledge_assistant.clients.llm import gather_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.indexing.extract import group
from knowledge_assistant.indexing.kinds import join_kinds
from knowledge_assistant.indexing.resolve import embed_groups, resolve
from knowledge_assistant.knowledge.graph_store import replace_knowledge
from knowledge_assistant.knowledge.identity import entity_id
from knowledge_assistant.lineage import activity, embedded
from knowledge_assistant.usage.tracker import UsageTracker


def context(document: dict) -> dict:
    """What a model given parts of the document knows about the whole."""
    return {
        "title": PurePath(document["filename"]).stem,
        "description": document.get("summary") or "-",
    }


async def _embed_facts(facts: list[dict], titles: dict[str, str]) -> None:
    statements = [f["statement"] for f in facts]
    vectors = await embedded(statements, [titles[f["chunk_id"]] for f in facts])
    for fact, vector in zip(facts, vectors, strict=True):
        fact["embedding"] = vector


async def build_knowledge(
    document: dict,
    chunks: list[dict],
    checked: list[tuple[list[dict], list[dict]]],
    tracker: UsageTracker,
) -> dict:
    """Entities to create, mentions and facts from each chunk's checked extraction."""
    title = context(document)["title"]
    # Mentions and facts are derived by this activity from the extractions they are checked from.
    made = {"activity": activity()}
    mentions = [mention | made for found, _ in checked for mention in found]
    facts = [fact | made for _, stated in checked for fact in stated]
    groups = group(mentions)
    await embed_groups(groups)
    titles = {c["id"]: f"{title} · {c['section']}" if c["section"] else title for c in chunks}
    # Facts embed on the encoder while resolution waits on the graph and the decision model.
    kinds = sorted({g["kind"] for g in groups if g["kind"]})
    ids, _, joins = await gather_calls(
        [
            resolve(document["space_id"], groups, tracker),
            _embed_facts(facts, titles),
            join_kinds(document["space_id"], kinds, tracker),
        ]
    )
    for mention in mentions:
        mention["entity_id"] = ids[mention["key"]]
    for fact in facts:
        fact["id"] = uuid.uuid4().hex
        fact["subject"] = ids[fact["subject"]]
        fact["object"] = ids[fact["object"]] if fact["object"] else None
        fact["based_on"] = ids[fact["based_on"]] if fact["based_on"] else None
        # Names apart in their passage can be one entity of the space.
        ends = {fact["subject"], fact["object"], fact["based_on"]}
        fact["names"] = sorted({ids[key] for key in fact["names"]} - ends)
    entities = {
        ids[g["key"]]: {
            "id": ids[g["key"]],
            "name": g["name"],
            "type": g["type"],
            "kind": g["kind"],
        }
        for g in groups
    }
    return {
        "entities": list(entities.values()),
        "mentions": mentions,
        "facts": facts,
        "kind_joins": joins,
        "stats": {
            "entities": len(entities),
            "facts": len(facts),
            # Groups that joined another entity of the document or of the space.
            "merged": sum(
                1 for g in groups if ids[g["key"]] != entity_id(document["space_id"], g["key"])
            ),
        },
    }


async def write_knowledge(
    document: dict, knowledge: dict, statuses: tuple[str, ...], also: dict | None = None
) -> bool:
    """Commits the knowledge to the graph, then what describes it, to a document still there."""
    await replace_knowledge(document, knowledge)
    # Counts and kind joins are the write's own output, published with the document they describe.
    written = {"knowledge": knowledge["stats"], "kind_joins": knowledge["kind_joins"]}
    written |= {"knowledge_activity": activity(), **(also or {})}
    query = {"_id": document["_id"], "status": {"$in": list(statuses)}}
    return bool((await documents.update_one(query, {"$set": written})).matched_count)
