import json
import re
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from bson import ObjectId
from langchain_core.messages import BaseMessage

from knowledge_assistant.chat import finding
from knowledge_assistant.chat.analysis import Analysis
from knowledge_assistant.chat.proof import claims
from knowledge_assistant.retrieval import finder
from knowledge_assistant.tables import discovery

SPACES = {"safety": "Workplace safety"}


def record(name: str, tables: list[dict] | None = None) -> dict:
    return {
        "_id": ObjectId(),
        "filename": name,
        "summary": f"About {name}",
        "space_id": "safety",
        **({"tables": tables} if tables else {}),
    }


def table(title: str, values: list[str], vector: list[float]) -> dict:
    return {
        "worksheet": "Table 1",
        "title": title,
        "description": "Injuries by industry.",
        "columns": [{"label": "Rate", "header": "Rate"}],
        "values": values,
        "embedding": vector,
        "page": 3,
        "cell_range": "A1:B90",
    }


def library(
    monkeypatch: pytest.MonkeyPatch, records: list[dict], passages: dict[str, int]
) -> SimpleNamespace:
    """A library whose documents rank in order, each with so many passages, and what was asked."""
    rows = [
        {"chunk_id": f"{r['filename']}-{n}", "document_id": str(r["_id"])}
        for r in records
        for n in range(passages.get(r["filename"], 1))
    ]
    asked = SimpleNamespace(judged=[], rankings=AsyncMock(return_value={"vector": rows}))

    async def read(chunk_ids: list[str]) -> list[dict]:
        return [{"chunk_id": i, "filename": i.rsplit("-", 1)[0], "text": i} for i in chunk_ids]

    async def chances(_: dict, __: str, items: list[dict], **context: str) -> list[float]:
        asked.judged.append(items)
        asked.request = context["request"]
        return [float(item["name"].split()[0]) for item in items]

    found = SimpleNamespace(to_list=AsyncMock(return_value=records))
    asked.find = Mock(return_value=found)
    monkeypatch.setattr(finder, "documents", SimpleNamespace(find=asked.find))
    monkeypatch.setattr(finder, "rankings", asked.rankings)
    monkeypatch.setattr(finder, "passages", read)
    monkeypatch.setattr(finder, "embed_query", AsyncMock(return_value=[1.0, 0.0]))
    monkeypatch.setattr(finder, "chances", chances)
    return asked


async def test_documents_are_judged_until_a_whole_wave_holds_none(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(finder, "WAVE", 2)
    names = ["0.6 a", "0.1 b", "0.2 c", "0.9 d", "0.1 e", "0.4 f", "0.9 unread"]
    asked = library(monkeypatch, [record(name) for name in names], {})
    found = await finder.find("fire", "Documents about fire", SPACES)
    # A match in the second wave opens the third, whose misses end the search.
    assert [len(wave) for wave in asked.judged] == [2, 2, 2]
    assert [document["filename"] for document in found] == ["0.9 d", "0.6 a"]
    assert asked.request == "Documents about fire"


async def test_a_long_document_leaves_room_for_the_others(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    records = [record("0.9 long"), record("0.8 short")]
    asked = library(monkeypatch, records, {"0.9 long": 90})
    found = await finder.find("accidents", "Documents about accidents", SPACES, ["a" * 24])
    assert [len(document["sources"]) for document in found] == [finder.PASSAGES, 1]
    query = asked.find.call_args.args[0]
    assert query["status"] == "indexed" and query["space_id"] == {"$in": ["safety"]}
    assert query["_id"] == {"$in": [ObjectId("a" * 24)]}
    # Every passage of every document in scope is ranked, however many one document has.
    ids = [str(r["_id"]) for r in records]
    asked.rankings.assert_awaited_once_with("accidents", ["safety"], ids, finder.EVERY)


async def test_a_workbook_is_judged_by_the_table_whose_row_names_the_topic(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    others = [f"industry number {n}" for n in range(200)]
    near = table("Near", others, [1.0, 0.0])
    named = table("Named", [*others, "agriculture forestry and fishing"], [0.0, 1.0])
    asked = library(monkeypatch, [record("0.1 leaflet"), record("0.9 book", [near, named])], {})
    [book] = await finder.find("forestry", "Documents about forestry", SPACES)
    source = book["sources"][-1]
    assert (source["worksheet"], source["cell_range"], source["page_start"]) == (
        "Table 1",
        "A1:B90",
        3,
    )
    rows = source["text"].split("Rows: ")[1]
    assert rows.startswith("agriculture forestry and fishing")
    assert len(rows) == discovery.LABEL_CHARS
    assert "Named" in next(i for i in asked.judged[0] if i["name"] == "0.9 book")["passages"][-1]


async def test_an_empty_scope_is_not_searched(monkeypatch: pytest.MonkeyPatch) -> None:
    asked = library(monkeypatch, [], {})
    assert await finder.find("fire", "Documents about fire", SPACES) == []
    asked.rankings.assert_not_awaited()


def source(name: str, text: str = "text") -> dict:
    return {"filename": name, "text": text, "document_id": name, "chunk_id": name}


def test_each_item_cites_its_own_document_and_none_is_dropped() -> None:
    described = [
        (source("Fire_plan [2].pdf"), "States the assembly point."),
        (source("Template.docx"), ""),
        (source("Policy.pdf"), "Names the fire wardens."),
    ]
    answer, sources = finding.listed(described, "en")
    assert answer == (
        "Documents found: 2\n\n"
        "- **Fire\\_plan \\[2\\].pdf**: States the assembly point. [1]\n"
        "- **Policy.pdf**: Names the fire wardens. [2]\n\n"
        "Possibly related: Template.docx [3]"
    )
    assert [s["filename"] for s in sources] == ["Fire_plan [2].pdf", "Policy.pdf", "Template.docx"]
    proved = claims(answer)
    assert [number for number, _ in proved] == [1, 2, 3]
    assert "wardens" in proved[1][1] and "assembly" not in proved[1][1]


def test_documents_only_related_are_named_after_saying_none_was_found() -> None:
    answer, sources = finding.listed([(source("Template.docx"), "")], "id")
    assert answer.startswith("Tidak ada dokumen") and answer.endswith("Template.docx [1]")
    assert len(sources) == 1


def test_a_description_covers_every_document_by_one_of_its_own_sources() -> None:
    group = ({"sources": [source("a"), source("a")]}, {"sources": [source("b")]})
    schema = finding._form(group).model_json_schema()
    assert schema["required"] == ["document_1", "document_2"]
    first, second = schema["$defs"]["Document1"], schema["$defs"]["Document2"]
    assert first["properties"]["source"]["enum"] == [1, 2]
    assert second["properties"]["source"]["const"] == 1
    assert set(first["required"]) == {"source", "sentence"}


def asked_for(topic: str, language: str = "en") -> Analysis:
    return Analysis(
        in_scope=True,
        language=language,
        intent="documents",
        topic=topic,
        question="Which documents cover fire?",
        reasoning_effort="high",
        unsafe=False,
    )


@pytest.fixture
def written(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    events: list[dict] = []
    monkeypatch.setattr(finding, "get_stream_writer", lambda: events.append)
    return events


async def test_a_long_list_is_described_in_groups_and_keeps_its_order(
    monkeypatch: pytest.MonkeyPatch, written: list[dict]
) -> None:
    calls = []

    class Model:
        def with_structured_output(self, form: type, **_: object) -> "Model":
            self.form = form
            return self

        async def ainvoke(self, messages: list[BaseMessage]) -> object:
            task = json.loads(messages[1].content)
            calls.append(len(self.form.model_fields))
            return self.form(
                **{
                    key: {"source": 1, "sentence": f"On {task[key]['name']} [9].\nMore."}
                    for key in self.form.model_fields
                }
            )

    names = [f"{n}.pdf" for n in range(12)]
    found = [{"filename": n, "summary": None, "sources": [source(n)]} for n in names]
    search = AsyncMock(return_value=found)
    monkeypatch.setattr(finding, "find", search)
    monkeypatch.setattr(finding, "chat_model", lambda *_, **__: Model())
    state = {
        "analysis": asked_for("fire"),
        "question": "Fire documents?",
        "space_ids": ["safety"],
        "space_names": {**SPACES, "hr": "HR"},
        "document_ids": ["a" * 24],
    }
    result = await finding.find_documents(state)
    search.assert_awaited_once_with("fire", "Which documents cover fire?", SPACES, ["a" * 24])
    assert sorted(calls) == [2, 10]
    assert re.findall(r"^- \*\*(\S+)\*\*: On \1 \. More\. \[(\d+)\]$", result["answer"], re.M) == [
        (name, str(n)) for n, name in enumerate(names, 1)
    ]
    assert result["sources"] == [document["sources"][0] for document in found]
    assert written[-1] == {"event": "token", "data": {"text": result["answer"]}}


async def test_a_request_without_a_topic_points_to_the_documents_page(
    monkeypatch: pytest.MonkeyPatch, written: list[dict]
) -> None:
    search = AsyncMock()
    monkeypatch.setattr(finding, "find", search)
    state = {"analysis": asked_for(" ", "id"), "space_ids": ["safety"], "space_names": SPACES}
    result = await finding.find_documents(state)
    search.assert_not_awaited()
    assert "[Documents](/documents)" in result["answer"] and result["sources"] == []
    assert result["answer"].startswith("Halaman") and result["status"] == "completed"
