from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest

from knowledge_assistant.retrieval import search
from knowledge_assistant.retrieval.fusion import reciprocal_rank_fusion


def test_items_found_by_several_rankings_come_first() -> None:
    vector = ["a", "b", "c"]
    fulltext = ["c", "d", "a"]

    assert reciprocal_rank_fusion([vector, fulltext]) == ["a", "c", "b", "d"]


def test_empty_rankings_are_ignored() -> None:
    assert reciprocal_rank_fusion([[], ["x"]]) == ["x"]


def test_full_text_queries_hold_words_and_never_operators() -> None:
    assert search.lucene_text("WHY NOT use A AND OR B?") == "why not use a and or b"
    assert search.lucene_text("EC-01 (draft)") == "ec 01 draft"
    assert search.lucene_text(" ?! ") == ""


async def test_a_question_without_words_skips_full_text_and_results_stay_in_the_spaces(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[str] = []

    async def rows(query: str, **_: object) -> list[dict]:
        calls.append(query)
        return []

    found = SimpleNamespace(to_list=AsyncMock(return_value=[]))
    find = Mock(return_value=found)
    monkeypatch.setattr(search, "embed", AsyncMock(return_value=[[0.0]]))
    monkeypatch.setattr(search, "rows", rows)
    monkeypatch.setattr(search, "documents", SimpleNamespace(find=find))
    assert await search.search("???", [], ["finance"], ["d" * 24]) == []
    assert search.FULLTEXT_QUERY not in calls and len(calls) == 2
    assert find.call_args.args[0]["space_id"] == {"$in": ["finance"]}


@pytest.mark.parametrize("documents", [None, ["d1"]])
async def test_graph_expansion_ranks_the_scoped_documents_entities(
    monkeypatch: pytest.MonkeyPatch, documents: list[str] | None
) -> None:
    asked = []

    async def rows(query: str, **params: object) -> list[dict]:
        asked.append(query)
        return []

    monkeypatch.setattr(search, "rows", rows)
    monkeypatch.setattr(search, "embed", AsyncMock(return_value=[[0.1], [0.2]]))
    await search.rankings("Who approves travel?", ["travel"], ["finance"], documents)
    expected = search.SCOPED_GRAPH_QUERY if documents else search.GRAPH_QUERY
    assert asked[-1] == expected
