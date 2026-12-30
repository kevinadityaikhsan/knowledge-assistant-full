"""A document is published only once every item it wrote leads back to a recorded run of it."""

from unittest.mock import AsyncMock

import pytest
from bson import ObjectId
from conftest import Records

from knowledge_assistant.indexing import lineage_check

DOCUMENT = ObjectId()
OTHER = ObjectId()


@pytest.fixture
def stored(monkeypatch: pytest.MonkeyPatch, lineage_records: dict) -> dict:
    """A Word document's whole line: its runs, answers, decision, graph items and page record."""
    runs = {
        name: {"_id": name, "subject": {"document": str(DOCUMENT)}}
        for name in ("convert", "ocr", "summarize", "chunk", "embed", "split", "extract", "write")
    }
    runs["embed"]["vectors"] = ["gemma@1"]
    runs["write"]["vectors"] = ["gemma@1"]
    runs["suggest"] = {"_id": "suggest", "subject": {"document": str(DOCUMENT)}}
    runs["sweep"] = {"_id": "sweep", "subject": {"space": "hse"}}
    runs["older"] = {"_id": "older", "subject": {"document": str(OTHER)}, "vectors": ["gemma@1"]}
    lineage_records["activities"].rows |= runs
    kept = {"page-1": "ocr", "summary": "summarize", "split-1": "split", "extract-1": "extract"}
    kept |= {"questions": "suggest", "jev-1": "chunk"}
    lineage_records["answers"].rows |= {
        answer: {"_id": answer, "activities": [run]} for answer, run in kept.items()
    }
    lineage_records["decisions"].rows["d1"] = {
        "_id": "d1",
        "activity": "chunk",
        "rests_on": [{"answer": "jev-1", "question": "goes_on"}],
    }
    document = {"_id": DOCUMENT, "space_id": "hse", "source_format": "docx", "status": "processing"}
    # Fields an upload writes empty, as the stored record holds them.
    document |= {"summary": None, "knowledge": None, "changes": None}
    document |= {"pdf_activity": "convert", "record_activity": "ocr"}
    document |= {"summary_activity": "summarize", "summary_answer": "summary"}
    document |= {"questions_activity": "suggest", "questions_answer": "questions"}
    document |= {"knowledge_activity": "write"}
    documents = Records()
    documents.rows = {
        DOCUMENT: document,
        OTHER: {"_id": OTHER, "space_id": "hse", "status": "indexed"},
    }
    monkeypatch.setattr(lineage_check, "documents", documents)
    html = '<section data-page="1" data-answers="page-1">\n<p>Rule.</p>\n</section>\n'
    html += '<section data-page="2" data-answers="">\n\n</section>\n'
    monkeypatch.setattr(lineage_check.storage, "get_file", AsyncMock(return_value=html.encode()))
    graph = [
        {
            "item": "passage c1",
            "runs": ["chunk", "embed", "split", "extract"],
            "answers": ["split-1", "extract-1"],
        },
        {"item": "fact f1", "runs": ["write"], "answers": []},
        {"item": "mention of e1 in passage c1", "runs": ["write"], "answers": []},
    ]
    monkeypatch.setattr(lineage_check, "rows", AsyncMock(return_value=graph))
    return {"document": document, "graph": graph, "html": html, "runs": runs, **lineage_records}


async def test_a_document_whose_every_item_leads_back_to_its_runs_passes(stored: dict) -> None:
    await lineage_check.check_lineage(DOCUMENT)


def _without_conversion(stored: dict) -> None:
    del stored["document"]["pdf_activity"]


def _changes_without_their_run(stored: dict) -> None:
    stored["document"]["changes"] = {"items": []}


def _foreign_run(stored: dict) -> None:
    stored["graph"][1]["runs"] = ["sweep"]


def _unkept_answer(stored: dict) -> None:
    del stored["answers"].rows["extract-1"]


def _answer_of_another_document(stored: dict) -> None:
    stored["answers"].rows["summary"]["activities"] = ["older"]


def _decision_without_answer(stored: dict) -> None:
    stored["decisions"].rows["d1"]["rests_on"][0]["answer"] = "gone"


def _passage_without_its_vector_run(stored: dict) -> None:
    stored["graph"][0]["runs"][1] = None


def _two_models(stored: dict) -> None:
    stored["runs"]["write"]["vectors"] = ["gemma@2"]


def _another_model_than_the_space(stored: dict) -> None:
    stored["runs"]["older"]["vectors"] = ["gemma@0"]


@pytest.mark.parametrize(
    ("broken", "named"),
    [
        (_without_conversion, "the document's pdf_activity, which names no run"),
        (_changes_without_their_run, "the document's changes_activity, which names no run"),
        (_foreign_run, "fact f1, whose run sweep is no run of the document"),
        (_unkept_answer, "passage c1, whose answer extract-1 is kept for no run"),
        (_answer_of_another_document, "summary_answer, whose answer summary is kept for no run"),
        (_decision_without_answer, "decision d1, whose answer gone is kept for no run"),
        (_passage_without_its_vector_run, "passage c1, which names no run"),
        (_two_models, "their runs name ['gemma@1', 'gemma@2']"),
        (_another_model_than_the_space, "gemma@1 beside the space's ['gemma@0']"),
    ],
    ids=lambda value: getattr(value, "__name__", "")[1:] or None,
)
async def test_each_break_fails_the_document_and_names_the_item_and_its_missing_link(
    stored: dict, broken: object, named: str
) -> None:
    broken(stored)
    with pytest.raises(RuntimeError, match="^Lineage stops at ") as failed:
        await lineage_check.check_lineage(DOCUMENT)
    assert named in str(failed.value)


async def test_a_page_holding_text_that_names_no_answer_fails(
    stored: dict, monkeypatch: pytest.MonkeyPatch
) -> None:
    html = stored["html"].replace('data-answers="page-1"', 'data-answers=""')
    monkeypatch.setattr(lineage_check.storage, "get_file", AsyncMock(return_value=html.encode()))
    with pytest.raises(RuntimeError, match="page 1: its section names no answer"):
        await lineage_check.check_lineage(DOCUMENT)


async def test_once_its_line_is_whole_a_document_lets_go_of_earlier_runs_nothing_names(
    stored: dict,
) -> None:
    stored["document"]["processing"] = {"round": 1}
    for run in stored["runs"].values():
        run["round"] = 1
    stored["runs"]["chunk"]["round"] = 0
    runs = stored["activities"].rows
    runs["old-merge"] = {"_id": "old-merge", "subject": {"document": str(DOCUMENT)}, "round": 0}
    stored["answers"].rows["old-jev"] = {"_id": "old-jev", "activities": ["old-merge"]}
    stored["decisions"].rows["d-old"] = {"_id": "d-old", "activity": "old-merge", "rests_on": []}
    named = await lineage_check.check_lineage(DOCUMENT)
    await lineage_check.released(DOCUMENT, named)
    # A superseded run goes with its decisions and answers, while one a passage names stays.
    assert "old-merge" not in runs and "chunk" in runs
    assert "d-old" not in stored["decisions"].rows and "old-jev" not in stored["answers"].rows
    assert "convert" in runs and "d1" in stored["decisions"].rows
