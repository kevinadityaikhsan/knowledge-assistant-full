"""An answer searches again for what its passages show it needs and do not hold."""

from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Self
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessageChunk, ToolMessage

from knowledge_assistant.chat import generation

HELD = {"chunk_id": "held", "document_id": "d1", "filename": "Guide.pdf", "text": "Ask the site."}
HELD |= {"page_start": 1, "page_end": 1}
FOUND = {"chunk_id": "new", "document_id": "d2", "filename": "Site.pdf", "text": "It has 12 staff."}
FOUND |= {"page_start": 3, "page_end": 3}


class Writer:
    """The answer model, giving its replies in turn and keeping what each turn was sent."""

    def __init__(self, replies: list[AIMessageChunk]) -> None:
        self.replies = replies
        self.sent: list[list] = []
        self.bound: list[list[str]] = []

    def bind_tools(self, tools: list, **_: object) -> Self:
        self.bound.append([tool.__name__ for tool in tools])
        return self

    def bind(self, **_: object) -> Self:
        self.bound.append([])
        return self

    async def astream(self, messages: list) -> AsyncIterator[AIMessageChunk]:
        self.sent.append(list(messages))
        yield self.replies[len(self.sent) - 1]


def _state() -> dict:
    analysis = SimpleNamespace(intent="knowledge", question="Staff?", language="en")
    return {"question": "Staff?", "analysis": analysis, "sources": [HELD], "space_ids": ["s1"]}


def _search(n: int, query: str = "the site's staff") -> dict:
    return {"name": "SearchDocuments", "id": f"c{n}", "args": {"query": query}}


async def test_searched_passages_continue_the_numbering_and_their_numbers_count_as_evidence(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    writer = Writer(
        [AIMessageChunk(content="", tool_calls=[_search(1)]), AIMessageChunk(content="12 [2].")]
    )
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    further = AsyncMock(return_value=[FOUND])
    monkeypatch.setattr(generation, "further", further)
    monkeypatch.setattr(generation, "told", AsyncMock(return_value=[]))
    tags: list[dict] = []
    monkeypatch.setattr(generation.tracing, "tag_trace", tags.append)
    events: list[dict] = []
    result = await generation.respond(_state(), "Answer.", "low", events.append)
    assert further.await_args.args == ("the site's staff", ["s1"], None, {"held"})
    assert result["sources"] == [HELD, FOUND]
    [reply] = [m for m in writer.sent[1] if isinstance(m, ToolMessage)]
    assert "[2] p. 3" in reply.content and "12 staff" in reply.content
    assert {"event": "status", "data": {"step": "searching", "space_ids": ["s1"]}} in events
    assert tags == []


async def test_a_search_finding_nothing_says_so_and_searches_share_the_call_budget(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = [_search(n) for n in range(generation.MAX_QUERIES + 1)]
    writer = Writer([AIMessageChunk(content="", tool_calls=calls), AIMessageChunk(content="None.")])
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    further = AsyncMock(return_value=[])
    monkeypatch.setattr(generation, "further", further)
    result = await generation.respond(_state(), "Answer.", "low", lambda _: None)
    replies = [m.content for m in writer.sent[1] if isinstance(m, ToolMessage)]
    assert further.await_count == generation.MAX_QUERIES
    assert replies[0] == "No further passage was found for this query."
    assert replies[-1] == "Error: no calls left."
    assert result["sources"] == [HELD]


@pytest.mark.parametrize("tables", [False, True])
async def test_three_turns_may_search_and_the_other_tools_outlast_them(
    monkeypatch: pytest.MonkeyPatch, tables: bool
) -> None:
    turns = [[_search(1), _search(2)], [_search(3)], [_search(4)]]
    writer = Writer([AIMessageChunk(content="", tool_calls=calls) for calls in turns])
    writer.replies.append(AIMessageChunk(content="Nothing more."))
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: writer)
    further = AsyncMock(return_value=[])
    monkeypatch.setattr(generation, "further", further)
    document = {"_id": "d1", "filename": "Absence.xlsx"}
    held = {"table_candidates": {"a1": (document, {"table": "t0"})}} if tables else {}
    result = await generation.respond(_state() | held, "Answer.", "low", lambda _: None)
    others = ["DescribeTable", "RunSql"] if tables else []
    assert writer.bound == [["SearchDocuments", *others]] * 3 + [others]
    assert further.await_count == 4 and result["answer"] == "Nothing more."
