"""The sentences of a cited passage marked as proof of an answer's claims."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import proof
from knowledge_assistant.decisions import NoulAnswer

PASSAGE = """# Leave
Staff get 25 days. Managers, e.g. Team leads, approve them.

| Role | Days |
|---|---|
| Intern | 12 |

12"""
ANSWER = {
    "_id": ObjectId(),
    "chatroom_id": ObjectId(),
    "citations": [
        {"n": 1, "chunk_id": "a"},
        {"n": 2, "chunk_id": "b", "worksheet": "Sheet1"},
    ],
}


def test_a_passage_splits_into_sentences_and_rows_without_page_numbers() -> None:
    assert proof.statements(PASSAGE) == [
        "# Leave",
        "Staff get 25 days.",
        "Managers, e.g. Team leads, approve them.",
        "| Role | Days |",
        "| Intern | 12 |",
    ]


def test_a_long_table_row_splits_into_the_lines_of_its_cells() -> None:
    row = f"| Falls | Keep floors dry.<br>Use a ladder. {'Check it weekly. ' * 10}|"
    assert proof.statements(row)[:3] == ["Falls", "Keep floors dry.", "Use a ladder."]


def test_a_sentence_that_wraps_onto_the_next_line_stays_whole() -> None:
    passage = """Report absences of more than

seven days. Keep a record.
a) each month
b) by name"""
    assert proof.statements(passage) == [
        "Report absences of more than seven days.",
        "Keep a record.",
        "a) each month",
        "b) by name",
    ]


async def test_the_sentences_judged_to_state_the_claim_are_returned_and_billed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked = {}

    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.update(payload)
        chances = {name: 0.9 if "25" in payload["state"][name] else 0.49 for name in SENTENCES}
        return SimpleNamespace(
            answers={name: NoulAnswer(type="noul", noul=chance) for name, chance in chances.items()}
        )

    SENTENCES = [f"sentence_{number}" for number in range(1, 6)]
    billed = AsyncMock()
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[{"text": PASSAGE}]))
    monkeypatch.setattr(proof, "decide", SimpleNamespace(ainvoke=decide))
    monkeypatch.setattr(proof, "bill_answer", billed)
    assert await proof.proof(ANSWER, 1, ["Leave is 25 days"]) == ["Staff get 25 days."]
    assert asked["state"]["claim"] == "Leave is 25 days"
    assert list(asked["questions"]) == SENTENCES
    assert billed.await_args.args[:2] == (ANSWER["_id"], ANSWER["chatroom_id"])


@pytest.mark.parametrize("source", [2, 3])
async def test_a_worksheet_and_an_unknown_source_ask_nothing(source: int) -> None:
    assert await proof.proof(ANSWER, source, ["Leave is 25 days"]) == []


async def test_a_passage_that_is_gone_has_no_proof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[]))
    assert await proof.proof(ANSWER, 1, ["Leave is 25 days"]) == []
