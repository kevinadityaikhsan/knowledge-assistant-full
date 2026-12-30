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
    monkeypatch.setattr(search, "queried", AsyncMock(return_value=[0.0]))
    monkeypatch.setattr(search, "rows", rows)
    monkeypatch.setattr(search, "documents", SimpleNamespace(find=find))
    assert await search.search(["???"], ["finance"], ["d" * 24]) == []
    assert search.FULLTEXT_QUERY not in calls and search.SCOPED_VECTOR_QUERY in calls
    assert find.call_args.args[0]["space_id"] == {"$in": ["finance"]}


DOCUMENT = "d" * 24


def _passage(name: str, text: str = "text") -> dict:
    return {
        "chunk_id": name,
        "document_id": DOCUMENT,
        "filename": "a.pdf",
        "section": None,
        "text": text,
    }


async def test_passages_keep_their_ranked_order_and_leave_out_a_withdrawn_one(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(search, "rows", AsyncMock(return_value=[_passage("a"), _passage("b")]))
    found = await search.passages(["b", "withdrawn", "a"])
    assert [row["chunk_id"] for row in found] == ["b", "a"]


async def test_a_reworded_search_reads_only_the_start_of_each_summary(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [{"filename": "a.pdf", "summary": "x" * 2000}, {"filename": "b.pdf", "summary": None}]
    cursor = SimpleNamespace(to_list=AsyncMock(return_value=records))
    cursor.limit = lambda _: cursor
    monkeypatch.setattr(search, "documents", SimpleNamespace(find=Mock(return_value=cursor)))
    first, second = await search.summaries(["hr"])
    assert len(first["summary"]) == search.SUMMARY_CHARS and second["summary"] == ""


def _judged(monkeypatch: pytest.MonkeyPatch, passages: list[dict], judge: object) -> None:
    monkeypatch.setattr(search, "rankings", AsyncMock(return_value={"vector": passages}))
    records = [{"_id": DOCUMENT, "summary": "What the document is."}]
    found = SimpleNamespace(to_list=AsyncMock(return_value=records))
    monkeypatch.setattr(search, "documents", SimpleNamespace(find=Mock(return_value=found)))
    monkeypatch.setattr(search, "rows", AsyncMock(return_value=passages))
    monkeypatch.setattr(decisions, "decide", SimpleNamespace(ainvoke=judge))


async def test_search_keeps_relevant_passages_most_relevant_first(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    scores = {"unrelated": 0.02, "definition": 0.2, "answer": 0.9}

    async def judge(payload: dict) -> SimpleNamespace:
        state = payload["state"]
        assert state["question"] == "How much leave?"
        # Each passage has a question of its own that names it.
        for name, question in payload["questions"].items():
            assert f"`{name}.text`" in question["instructions"]
        return SimpleNamespace(
            answer="answer",
            answers={
                n: SimpleNamespace(noul=scores[state[n]["text"]]) for n in payload["questions"]
            },
        )

    _judged(monkeypatch, [_passage(name, name) for name in scores], judge)
    found = await search.search(["How much leave?"], ["hr"])
    assert [row["chunk_id"] for row in found] == ["answer", "definition"]


async def test_a_passage_brings_what_its_document_is_and_is_judged_by_its_own_words(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def judge(payload: dict) -> SimpleNamespace:
        # A judge that reads what a document is about finds its other pages relevant as well.
        assert "What the document is." not in str(payload)
        return SimpleNamespace(
            answer="answer", answers={n: SimpleNamespace(noul=0.9) for n in payload["questions"]}
        )

    _judged(monkeypatch, [_passage("a"), _passage("b")], judge)
    first = await search.search(["How much leave?"], ["hr"])
    later = await search.further("How much leave?", ["hr"], None, {"a"})
    assert [row["summary"] for row in first + later] == ["What the document is."] * 3


async def test_a_search_judges_only_the_best_of_its_rankings(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    judged = []

    async def judge(payload: dict) -> SimpleNamespace:
        judged.extend(payload["state"][name]["text"] for name in payload["questions"])
        return SimpleNamespace(
            answer="answer", answers={n: SimpleNamespace(noul=0.9) for n in payload["questions"]}
        )

    names = [f"p{n}" for n in range(search.CANDIDATES * 2)]
    _judged(monkeypatch, [_passage(name, name) for name in names], judge)
    await search.search(["How much leave?"], ["hr"])
    assert sorted(judged) == sorted(names[: search.CANDIDATES])


async def test_a_search_fails_when_its_passages_cannot_be_judged(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _judged(monkeypatch, [_passage("first")], AsyncMock(side_effect=httpx.ConnectError("down")))
    with pytest.raises(httpx.ConnectError):
        await search.search(["How much leave?"], ["hr"])


async def test_a_spent_budget_stops_the_search(monkeypatch: pytest.MonkeyPatch) -> None:
    request = httpx.Request("POST", "http://litellm")
    spent = httpx.HTTPStatusError("", request=request, response=httpx.Response(402))
    _judged(monkeypatch, [_passage("first")], AsyncMock(side_effect=spent))
    with pytest.raises(httpx.HTTPStatusError):
        await search.search(["How much leave?"], ["hr"])


async def test_a_further_search_judges_its_own_query_and_adds_only_new_passages_that_fit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[str] = []

    async def judge(payload: dict) -> SimpleNamespace:
        asked.append(payload["state"]["question"])
        return SimpleNamespace(
            answer="answer", answers={n: SimpleNamespace(noul=0.9) for n in payload["questions"]}
        )

    third = "x" * (search.SEARCH_CHARS // 3)
    names = ["held", "a", "b", "c", "d"]
    _judged(monkeypatch, [_passage(name, third) for name in names], judge)
    found = await search.further("staff of the site", ["hr"], None, {"held"})
    assert search.rankings.await_args.args[0] == "staff of the site"
    assert set(asked) == {"staff of the site"}
    assert [row["chunk_id"] for row in found] == ["a", "b", "c"]


def test_evidence_fits_its_size_and_a_long_passage_leaves_room_for_a_short_one() -> None:
    half = search.EVIDENCE_CHARS // 2
    passages = [_passage("a", "x" * half), _passage("b", "x" * (half + 1)), _passage("c", "x")]
    assert [row["chunk_id"] for row in search.fitting(passages)] == ["a", "c"]


async def test_a_further_search_returns_its_best_passage_however_long(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def judge(payload: dict) -> SimpleNamespace:
        return SimpleNamespace(
            answer="answer", answers={n: SimpleNamespace(noul=0.9) for n in payload["questions"]}
        )

    long = "x" * (search.SEARCH_CHARS + 1)
    _judged(monkeypatch, [_passage("a", long), _passage("b", long)], judge)
    found = await search.further("staff of the site", ["hr"], None, set())
    assert [row["chunk_id"] for row in found] == ["a"]


async def test_many_passages_share_requests_in_order_and_a_long_one_fills_its_own(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sizes = []

    async def judge(payload: dict) -> SimpleNamespace:
        sizes.append(len(payload["questions"]))
        texts = {n: payload["state"][n]["text"] for n in payload["questions"]}
        return SimpleNamespace(
            answer="answer",
            answers={n: SimpleNamespace(noul=float(t[:3])) for n, t in texts.items()},
        )

    long = decisions.JUDGED_CHARS
    texts = [f"0.{n}" for n in range(1, 6)] + ["0.6" + "x" * long]
    monkeypatch.setattr(decisions, "decide", SimpleNamespace(ainvoke=judge))
    found = await search.relevance("How much leave?", [_passage(t, t) for t in texts])
    assert found == [0.1, 0.2, 0.3, 0.4, 0.5, 0.6] and sizes == [4, 1, 1]


async def test_mock_mode_finds_passages_relevant() -> None:
    assert min(await search.relevance("How much leave?", [_passage("first")])) >= search.RELEVANT


async def test_the_parts_of_a_question_take_turns_filling_the_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def judge(payload: dict) -> SimpleNamespace:
        state, answers = payload["state"], {}
        for key in payload["questions"]:
            name = state[key]["text"]
            near = name.startswith(state["question"])
            score = 0.9 - 0.1 * int(name[-1]) if near else 0.01
            answers[key] = SimpleNamespace(noul=score)
        return SimpleNamespace(answer="answer", answers=answers)

    names = ["leave1", "leave2", "leave3", "travel1"]
    _judged(monkeypatch, [_passage(name, name) for name in names], judge)
    found = await search.search(["leave", "travel"], ["hr"])
    assert [row["chunk_id"] for row in found] == ["leave1", "travel1", "leave2", "leave3"]


def test_the_word_index_reads_the_words_a_reader_sees() -> None:
    from knowledge_assistant.clients.neo4j import SCHEMA
    from knowledge_assistant.knowledge.graph_store import WRITE_CHUNKS

    assert "seen: chunk.seen" in WRITE_CHUNKS
    assert any("chunk_seen" in index and "[c.seen]" in index for index in SCHEMA)
    assert "'chunk_seen'" in search.FULLTEXT_QUERY
