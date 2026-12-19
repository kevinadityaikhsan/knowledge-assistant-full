from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.clients.neo4j import lucene_words, spellings
from knowledge_assistant.spaces import search
from knowledge_assistant.spaces.facts import assemble


def _ref(entity_id: str) -> dict:
    return {"id": entity_id, "name": entity_id.upper(), "type": "role"}


def test_paths_list_their_entities_and_the_facts_between_them() -> None:
    found = [{"entities": ["a", "b", "c"], "facts": ["f1", "f2"]}]
    facts = {"f1": {"id": "f1"}, "f2": {"id": "f2"}}
    entities = {key: _ref(key) for key in "abc"}

    paths = assemble(found, facts, entities)

    assert [entity["id"] for entity in paths[0]["entities"]] == ["a", "b", "c"]
    assert [fact["id"] for fact in paths[0]["facts"]] == ["f1", "f2"]


def test_a_path_whose_fact_is_gone_is_left_out() -> None:
    found = [
        {"entities": ["a", "b"], "facts": ["f1"]},
        {"entities": ["a", "c", "b"], "facts": ["gone", "f2"]},
    ]
    facts = {"f1": {"id": "f1"}, "f2": {"id": "f2"}}
    entities = {key: _ref(key) for key in "abc"}

    assert len(assemble(found, facts, entities)) == 1


def test_search_words_become_prefixes_and_close_spellings() -> None:
    assert lucene_words("Petty cash") == "(petty* OR petty~) AND (cash* OR cash~)"
    assert lucene_words("HR") == "hr*"
    assert lucene_words("EC-01?") == "ec* AND 01*"
    assert lucene_words("  ") == ""


def test_a_word_bears_as_many_slips_as_leave_it_recognisable() -> None:
    assert spellings("bristoll") == ["bristoll", "bristoll~1", "bristoll~2"]
    assert spellings("leeds") == ["leeds", "leeds~1"]
    assert spellings("di") == ["di"]
    # Another digit names another year.
    assert spellings("2018") == ["2018"] and spellings("covid19") == ["covid19"]


async def test_fact_search_asks_the_indexes_for_more_matches_than_it_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    async def rows(statement: str, **params: object) -> list[dict]:
        asked.append(params["candidates"])
        return [{"id": f"{len(asked)}-{n}"} for n in range(5)]

    monkeypatch.setattr(search, "rows", rows)
    monkeypatch.setattr(search, "embed_query", AsyncMock(return_value=[0.1]))
    monkeypatch.setattr(search, "public_facts", AsyncMock(side_effect=lambda found, _: found))
    # Document and relation filters apply after the indexes, so both searches oversample.
    found = await search.search_facts("finance", "claim deadline", 8, ["document"], ["deadline"])
    assert asked == [search.SEARCH_CANDIDATES] * 2
    assert len(found) == 8


async def test_a_search_across_spaces_takes_the_best_of_each_in_turn(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def published(space_id: str) -> list[str]:
        return [] if space_id == "empty" else [f"{space_id}-doc"]

    async def entities(space_id: str, *_: object) -> list[dict]:
        found = [{"id": f"{space_id}-{n}", "match": "name"} for n in range(2)]
        return found + [{"id": f"{space_id}-near-{n}", "match": "meaning"} for n in range(4)]

    async def facts(space_id: str, *_: object) -> list[dict]:
        return [{"id": f"{space_id}-fact", "match": "words"}]

    found = AsyncMock(return_value=[{"_id": "d1", "filename": "A.pdf", "space_id": "hr"}])
    cursor = SimpleNamespace(limit=lambda _: SimpleNamespace(to_list=found))
    finds = []
    monkeypatch.setattr(search, "published_ids", published)
    monkeypatch.setattr(search, "find_entities", entities)
    monkeypatch.setattr(search, "search_facts", facts)
    monkeypatch.setattr(
        search, "documents", SimpleNamespace(find=lambda *args: finds.append(args) or cursor)
    )
    result = await search.search(
        "leave (paid)", ["hr", "finance", "empty"], {"_id": 1, "role": "user"}
    )
    assert [topic["id"] for topic in result["topics"][:4]] == [
        "hr-0",
        "finance-0",
        "hr-1",
        "finance-1",
    ]
    assert len(result["topics"]) == search.SHOWN["topics"]
    assert {fact["space_id"] for fact in result["facts"]} == {"hr", "finance"}
    assert result["documents"] == [
        {"id": "d1", "filename": "A.pdf", "summary": None, "space_id": "hr"}
    ]
    query = finds[0][0]
    assert query["$and"][0]["$or"][0]["filename"]["$regex"] == r"leave\ \(paid\)"
    # A regular user sees shared documents and their own, never another person's upload.
    assert "$or" in query["$and"][1]
