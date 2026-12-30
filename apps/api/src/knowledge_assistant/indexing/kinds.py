"""A space's kinds joined where two printed labels name one sort of thing, as the judge decides."""

from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.indexing.resolve import (
    CANDIDATE_SIMILARITY,
    NEIGHBOURS,
    cosine,
    judge_merges,
    root,
)
from knowledge_assistant.knowledge.graph_store import PUBLISHED
from knowledge_assistant.knowledge.identity import identity_key
from knowledge_assistant.knowledge.kinds import kind_joins
from knowledge_assistant.lineage import embedded
from knowledge_assistant.usage.tracker import UsageTracker

KINDS = f"""MATCH (e:Entity {{space_id: $space_id}}) WHERE e.kind IS NOT NULL AND {PUBLISHED}
RETURN DISTINCT e.kind AS kind ORDER BY kind"""


async def join_kinds(space_id: str, kinds: list[str], tracker: UsageTracker) -> list[dict]:
    """Each new kind's key and the label of the space's kind it names the same sort of thing as."""
    joins = await kind_joins(space_id)
    held = [row["kind"] for row in await rows(KINDS, space_id=space_id)]
    # A label already joined, or of a key the space holds, is no new kind.
    known = {identity_key(label): joins.get(identity_key(label), label) for label in held}
    known |= {key: label for key, label in joins.items()}
    new = list(dict.fromkeys(k for k in kinds if k and identity_key(k) not in known))
    if not new:
        return []
    groups = list(dict.fromkeys(known.values()))
    labels = groups + new
    vectors = dict(zip(labels, await embedded(labels), strict=True))
    pairs = []
    for at, label in enumerate(new):
        # A new kind is compared with the space's kinds and with the document's earlier new ones.
        others = groups + new[:at]
        scored = sorted(((cosine(vectors[label], vectors[o]), o) for o in others), reverse=True)
        near = [other for score, other in scored[:NEIGHBOURS] if score >= CANDIDATE_SIMILARITY]
        pairs += [(label, other) for other in near]

    def kind(label: str) -> dict:
        return {"name": label, "type": "kind", "key": identity_key(label)}

    judged = await judge_merges([(kind(a), kind(b)) for a, b in pairs], tracker, of="kind")
    parent = {label: label for label in labels}
    for (label, other), same in zip(pairs, judged, strict=True):
        if same and root(parent, label) != root(parent, other):
            # A kind the space holds stays the label its group goes by.
            parent[root(parent, label)] = root(parent, other)
    # The document's joins are published with it, so no other document reads them before.
    return [{"key": identity_key(label), "label": root(parent, label)} for label in new]
