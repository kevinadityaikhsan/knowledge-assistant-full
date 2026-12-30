"""An answer is told which of its own sources are known to disagree."""

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from langchain_core.messages import AIMessageChunk

from knowledge_assistant.chat import disagreements, generation
from knowledge_assistant.chat.prompts import GENERATE_SYSTEM


def _source(document: str, text: str) -> dict:
    return {
        "chunk_id": f"{document}-{text[:5]}",
        "document_id": document,
        "filename": f"{document}.pdf",
        "text": text,
        "page_start": 1,
        "page_end": 1,
    }


def _side(source: dict, statement: str) -> dict:
    return {
        "document_id": source["document_id"],
        "chunk_id": source["chunk_id"],
        "statement": statement,
    }


REPORT = _source("report", "<h1>Key facts</h1><p><b>126</b><br>Workers killed in 2025/26.</p>")
REPORT_END = _source("report", "<p>Sources and methods.</p>")
GUIDE = _source("guide", "<p>In 2025/26, 151 workers were killed.</p>")
FOUND = {
    "document_ids": ["guide", "report"],
    "statements": [
        _side(GUIDE, "151 workers were killed in 2025/26."),
        _side(REPORT, "126 workers were killed in 2025/26."),
    ],
}
SAID = ["[3] 151 workers were killed in 2025/26.", "[2] 126 workers were killed in 2025/26."]


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """The open disagreements, with the queries that read them."""
    queries: list[dict] = []

    def find(query: dict, *_: object) -> SimpleNamespace:
        queries.append(query)
        return SimpleNamespace(to_list=AsyncMock(return_value=[FOUND]))

    monkeypatch.setattr(disagreements, "conflicts", SimpleNamespace(find=find))
    return queries


async def test_each_statement_is_told_under_the_source_of_the_passage_it_stands_in(
    stored: list[dict],
) -> None:
    assert await disagreements.told([REPORT_END, REPORT, GUIDE]) == [SAID]
    [query] = stored
    # An admin's dismissal says the documents agree.
    assert query["status"] == "open"


@pytest.mark.parametrize(
    "sources",
    [[], [REPORT], [REPORT_END, GUIDE]],
    ids=["no source", "one document", "another page of the second document"],
)
async def test_a_disagreement_with_a_page_the_answer_lacks_is_left_out(
    stored: list[dict], sources: list[dict]
) -> None:
    assert await disagreements.told(sources) == []


async def test_a_further_search_tells_only_the_disagreements_its_passages_bring(
    stored: list[dict], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(generation, "further", AsyncMock(return_value=[GUIDE]))
    state = {"sources": [REPORT_END, REPORT], "space_ids": ["s1"]}
    loop = generation.Loop(state, lambda _: None)
    call = {"name": "SearchDocuments", "id": "c1", "args": {"query": "workers killed"}}
    [reply] = await loop.replies(AIMessageChunk(content="", tool_calls=[call]))
    assert "[3] p. 1" in reply.content
    assert "source_disagreements" in reply.content and SAID[0] in reply.content
    # What the answer was told before it searched is not repeated.
    assert await disagreements.told([REPORT_END, REPORT, GUIDE, REPORT_END], since=4) == []


@pytest.mark.parametrize("sources", [[REPORT, GUIDE], [REPORT]], ids=["both", "one"])
async def test_the_request_ends_with_the_disagreements_its_rule_names(
    stored: list[dict], monkeypatch: pytest.MonkeyPatch, sources: list[dict]
) -> None:
    sent = []

    async def astream(messages: list) -> AsyncIterator[AIMessageChunk]:
        sent.extend(messages)
        yield AIMessageChunk(content="They disagree [1][2].")

    model = SimpleNamespace(astream=astream, bind_tools=lambda *_, **__: model)
    monkeypatch.setattr(generation, "chat_model", lambda *_, **__: model)
    analysis = SimpleNamespace(intent="knowledge", question="Killed?", language="en")
    state = {"question": "Killed?", "analysis": analysis, "sources": sources}
    await generation.respond(state, GENERATE_SYSTEM, "low", lambda _: None, {"history": []})
    system, request = sent
    assert "source_disagreements" in system.content
    assert (list(json.loads(request.content))[-1] == "source_disagreements") is (len(sources) == 2)
