"""What an answer's sources are known to disagree on, as indexing found and no admin dismissed."""

from knowledge_assistant.clients.mongo import conflicts
from knowledge_assistant.knowledge.identity import squash


def _number(side: dict, sources: list[dict]) -> int | None:
    """The number of the source that holds a statement's quote."""
    quote = squash(side["quote"])
    for number, source in enumerate(sources, 1):
        if source["document_id"] == side["document_id"] and quote in squash(source["text"]):
            return number
    return None


async def told(sources: list[dict], since: int = 1) -> list[list[str]]:
    """The statements of each disagreement between sources that one from `since` on completes."""
    # Both statements stand in the answer's own sources, so it can read and cite each.
    documents = sorted({source["document_id"] for source in sources})
    if len(documents) < 2:
        return []
    query = {"status": "open", "document_ids": {"$in": documents}}
    found = []
    for conflict in await conflicts.find(query, {"statements": 1}).to_list():
        sides = [(_number(side, sources), side["statement"]) for side in conflict["statements"]]
        numbers = [number for number, _ in sides]
        if None not in numbers and max(numbers) >= since:
            found.append([f"[{number}] {statement}" for number, statement in sides])
    return found
