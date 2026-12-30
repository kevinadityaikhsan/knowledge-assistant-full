"""A space's kinds of things as its documents name them, and its owner's renames and joins."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from knowledge_assistant.auth.deps import AdminUser, current_user
from knowledge_assistant.clients.mongo import spaces
from knowledge_assistant.clients.neo4j import rows
from knowledge_assistant.knowledge.identity import identity_key
from knowledge_assistant.shared.catalog import Name
from knowledge_assistant.spaces.catalog import SpaceId, require_space
from knowledge_assistant.spaces.evidence import kind_names, owner_kind_names, published_ids, shown

router = APIRouter(tags=["spaces"], dependencies=[Depends(current_user)])

# A kind's examples, as few as tell what sort of thing it names.
EXAMPLES = 3

KINDS_QUERY = """MATCH (e:Entity {space_id: $space_id})
WHERE e.kind IS NOT NULL
  AND EXISTS { MATCH (c:Chunk)-[:MENTIONS]->(e) WHERE c.document_id IN $published_ids }
RETURN e.kind AS kind, e.name AS name
ORDER BY name"""


class KindName(BaseModel):
    kind: Name
    name: Name


async def space_kinds(space_id: str) -> list[dict]:
    """The space's kinds, one for each spelling of a name, with how many things each names."""
    names = await kind_names(space_id)
    found = await rows(KINDS_QUERY, space_id=space_id, published_ids=await published_ids(space_id))
    kinds: dict[str, dict] = {}
    for row in found:
        kind = shown(row["kind"], names)
        item = kinds.setdefault(identity_key(kind), {"kind": kind, "entities": 0, "examples": []})
        item["entities"] += 1
        if len(item["examples"]) < EXAMPLES:
            item["examples"].append(row["name"])
    return sorted(kinds.values(), key=lambda item: (-item["entities"], item["kind"]))


@router.get("/spaces/{space_id}/kinds", dependencies=[Depends(require_space)])
async def list_kinds(space_id: SpaceId, _: AdminUser) -> list[dict]:
    """The kinds of things the space's documents name, most named first."""
    return await space_kinds(space_id)


@router.put("/spaces/{space_id}/kinds", dependencies=[Depends(require_space)])
async def name_kind(space_id: SpaceId, body: KindName, _: AdminUser) -> list[dict]:
    """Renames a kind, which joins it to another kind of that name."""
    names = await owner_kind_names(space_id)
    # Kinds renamed to this one before follow it, so one rename joins them all.
    renamed = {
        key: body.name
        for key, name in names.items()
        if identity_key(name) == identity_key(body.kind)
    }
    names |= renamed | {identity_key(body.kind): body.name}
    await spaces.update_one({"_id": space_id}, {"$set": {"kind_names": names}})
    return await space_kinds(space_id)
