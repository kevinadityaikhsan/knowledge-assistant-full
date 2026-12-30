"""Picks from the questions the documents answer, in the language the reader chose for them."""

import random
import re
from collections.abc import AsyncIterator
from itertools import chain, zip_longest

from bson import ObjectId

from knowledge_assistant.clients.mongo import documents

STARTERS = 4
RELATED = 3
WORD = re.compile(r"\w+")


def text(question: dict, language: str) -> str:
    return question["id"] if language == "id" else question["en"]


def normalise(sentence: str) -> str:
    return " ".join(WORD.findall(sentence.casefold()))


def round_robin(pools: list[list[dict]], count: int) -> list[dict]:
    """One question from each pool in turn, so several documents share the starting points."""
    taken = (item for item in chain.from_iterable(zip_longest(*pools)) if item is not None)
    return [item for _, item in zip(range(count), taken, strict=False)]


async def starters(space_id: str, language: str) -> list[str]:
    """Questions from the space's active documents, shuffled, a document at a time."""
    found = await documents.find(
        {"space_id": space_id, "status": "indexed", "questions": {"$ne": None}},
        {"questions": 1},
    ).to_list()
    pools = [random.sample(d["questions"], len(d["questions"])) for d in found]
    random.shuffle(pools)
    return [text(question, language) for question in round_robin(pools, STARTERS)]


async def about_entity(
    space_id: str, entity_id: str, language: str, document_id: str | None = None
) -> list[str]:
    """Questions that active documents, or one of them, answer with facts about the entity."""
    query = {"space_id": space_id, "status": "indexed", "questions.entities": entity_id}
    if document_id:
        query["_id"] = ObjectId(document_id) if ObjectId.is_valid(document_id) else None
    found = await documents.find(query, {"questions": 1}).to_list()
    questions = [q for d in found for q in d["questions"] if entity_id in q["entities"]]
    return [text(question, language) for question in questions[:RELATED]]


def rank_next(
    found: list[dict], cited: list[str], mentioned: set[str], asked: list[str], language: str
) -> list[str]:
    """The cited documents' questions in citation order, without those the chat already asked."""
    seen = {normalise(sentence) for sentence in asked}
    order = {document_id: index for index, document_id in enumerate(cited)}
    candidates = []
    for document in found:
        for question in document.get("questions") or []:
            if normalise(question["en"]) in seen or normalise(question["id"]) in seen:
                continue
            overlap = len(mentioned & set(question["entities"]))
            candidates.append((-overlap, order[str(document["_id"])], text(question, language)))
    candidates.sort()
    return [sentence for _, _, sentence in candidates[:RELATED]]


async def next_questions(
    citations: list[dict], mentioned: set[str], asked: AsyncIterator[str], language: str
) -> list[str]:
    """What to ask next after an answer with these citations, whose passages name `mentioned`."""
    cited = list(dict.fromkeys(citation["document_id"] for citation in citations))
    if not cited:
        return []
    found = await documents.find(
        {"_id": {"$in": [ObjectId(document_id) for document_id in cited]}, "status": "indexed"},
        {"questions": 1},
    ).to_list()
    pairs = [
        (normalise(question["en"]), normalise(question["id"]))
        for document in found
        for question in document.get("questions") or []
    ]
    candidates = set(chain.from_iterable(pairs))
    seen = set()
    if candidates:
        async for sentence in asked:
            if (value := normalise(sentence)) in candidates:
                seen.add(value)
                if all(en in seen or id_ in seen for en, id_ in pairs):
                    break
    return rank_next(found, cited, mentioned, list(seen), language)
