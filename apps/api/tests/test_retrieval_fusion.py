from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import httpx
import pytest

from knowledge_assistant import decisions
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
    assert await search.search(["???"], [], ["finance"], ["d" * 24]) == []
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


def _passage(name: str, text: str = "text") -> dict:
    return {
        "chunk_id": name,
        "document_id": "d1",
        "filename": "a.pdf",
        "section": None,
        "text": text,
    }


def _judged(monkeypatch: pytest.MonkeyPatch, passages: list[dict], judge: object) -> None:
    monkeypatch.setattr(search, "rankings", AsyncMock(return_value={"vector": passages}))
    monkeypatch.setattr(search, "indexed", AsyncMock(return_value={"d1"}))
    monkeypatch.setattr(decisions, "decide", SimpleNamespace(ainvoke=judge))


async def test_search_keeps_relevant_passages_most_relevant_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scores = {"unrelated": 0.02, "definition": 0.2, "answer": 0.9}

    async def judge(payload: dict) -> SimpleNamespace:
        assert payload["state"]["question"] == "How much leave?"
        score = scores[payload["state"]["passage"]["text"]]
        return SimpleNamespace(answers={"holds": SimpleNamespace(noul=score)})

    _judged(monkeypatch, [_passage(name, name) for name in scores], judge)
    found = await search.search(["How much leave?"], [], ["hr"])
    assert [row["chunk_id"] for row in found] == ["answer", "definition"]


async def test_search_keeps_the_fused_order_when_relevance_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    passages = [_passage("first"), _passage("second")]
    _judged(monkeypatch, passages, AsyncMock(side_effect=httpx.ConnectError("down")))
    assert await search.search(["How much leave?"], [], ["hr"]) == passages


async def test_a_spent_budget_stops_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "http://litellm")
    spent = httpx.HTTPStatusError("", request=request, response=httpx.Response(402))
    _judged(monkeypatch, [_passage("first")], AsyncMock(side_effect=spent))
    with pytest.raises(httpx.HTTPStatusError):
        await search.search(["How much leave?"], [], ["hr"])


def test_evidence_fits_its_size_and_a_long_passage_leaves_room_for_a_short_one() -> None:
    half = search.EVIDENCE_CHARS // 2
    passages = [_passage("a", "x" * half), _passage("b", "x" * (half + 1)), _passage("c", "x")]
    assert [row["chunk_id"] for row in search.fitting(passages)] == ["a", "c"]


async def test_mock_mode_finds_passages_relevant() -> None:
    assert min(await search.relevance("How much leave?", [_passage("first")])) >= search.RELEVANT


async def test_the_parts_of_a_question_take_turns_filling_the_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def judge(payload: dict) -> SimpleNamespace:
        wanted, name = payload["state"]["question"], payload["state"]["passage"]["text"]
        score = 0.9 - 0.1 * int(name[-1]) if name.startswith(wanted) else 0.01
        return SimpleNamespace(answers={"holds": SimpleNamespace(noul=score)})

    names = ["leave1", "leave2", "leave3", "travel1"]
    _judged(monkeypatch, [_passage(name, name) for name in names], judge)
    found = await search.search(["leave", "travel"], [], ["hr"])
    assert [row["chunk_id"] for row in found] == ["leave1", "travel1", "leave2", "leave3"]
