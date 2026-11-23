from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.clients.neo4j import lucene_words
from knowledge_assistant.spaces import facts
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


async def test_fact_search_asks_the_indexes_for_more_matches_than_it_shows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = []

    async def rows(statement: str, **params: object) -> list[dict]:
        asked.append(params["candidates"])
        return [{"id": f"{len(asked)}-{n}"} for n in range(5)]

    monkeypatch.setattr(facts, "rows", rows)
    monkeypatch.setattr(facts, "embed_query", AsyncMock(return_value=[0.1]))
    monkeypatch.setattr(facts, "public_facts", AsyncMock(side_effect=lambda found, _: found))
    # Document and relation filters apply after the indexes, so both searches oversample.
    found = await facts.search_facts("finance", "claim deadline", 8, ["document"], ["deadline"])
    assert asked == [facts.SEARCH_CANDIDATES] * 2
    assert len(found) == 8
