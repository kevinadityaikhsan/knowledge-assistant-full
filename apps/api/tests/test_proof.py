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


def test_each_marker_cites_the_words_before_it() -> None:
    answer = "Leave is 25 days [1]. Your manager approves it [1][2].\n- Ask HR [3]\n[2] alone"
    assert proof.claims(answer) == [
        (1, "Leave is 25 days"),
        (1, "Your manager approves it"),
        (2, "Your manager approves it"),
        (3, "- Ask HR"),
        (2, ""),
    ]


def judged(asked: list[dict]):
    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.append(payload)
        chances = {name: 0.9 if "25" in payload["state"][name] else 0.49 for name in SENTENCES}
        return SimpleNamespace(
            answers={name: NoulAnswer(type="noul", noul=chance) for name, chance in chances.items()}
        )

    return SimpleNamespace(ainvoke=decide)


SENTENCES = [f"sentence_{number}" for number in range(1, 6)]


async def test_every_marker_is_proved_once_stored_and_billed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[dict] = []
    billed, stored = AsyncMock(), AsyncMock()
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[{"text": PASSAGE}]))
    monkeypatch.setattr(proof, "decide", judged(asked))
    monkeypatch.setattr(proof, "bill_answer", billed)
    monkeypatch.setattr(proof, "messages", SimpleNamespace(update_one=stored))
    answer = {**ANSWER, "content": "Leave is 25 days [1]. Again [1][1]. See the sheet [2]."}
    proofs = await proof.prove(answer)
    assert proofs == [
        {"source": 1, "quotes": ["Staff get 25 days."]},
        {"source": 1, "quotes": ["Staff get 25 days."]},
        {"source": 1, "quotes": ["Staff get 25 days."]},
        {"source": 2, "quotes": []},
    ]
    # "Again" cites the same source twice but is judged once, and a worksheet is never judged.
    assert [payload["state"]["claim"] for payload in asked] == ["Leave is 25 days", "Again"]
    assert list(asked[0]["questions"]) == SENTENCES
    assert billed.await_args.args[:2] == (ANSWER["_id"], ANSWER["chatroom_id"])
    query, change = stored.await_args.args
    assert query == {"_id": ANSWER["_id"], "proofs": {"$exists": False}}
    assert change == {"$set": {"proofs": proofs}}


async def test_a_proved_answer_asks_nothing(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof, "rows", AsyncMock(side_effect=AssertionError))
    kept = [{"source": 1, "quotes": ["Staff get 25 days."]}]
    assert await proof.prove({**ANSWER, "content": "x [1]", "proofs": kept}) == kept


async def test_a_passage_that_is_gone_has_no_proof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[]))
    monkeypatch.setattr(proof, "bill_answer", AsyncMock())
    monkeypatch.setattr(proof, "messages", SimpleNamespace(update_one=AsyncMock()))
    assert await proof.prove({**ANSWER, "content": "Leave [1] and [3]"}) == [
        {"source": 1, "quotes": []},
        {"source": 3, "quotes": []},
    ]


SHEET = {
    "computed": False,
    "columns": [
        {"letter": "A", "header": "Industry"},
        {"letter": "B", "header": "Year"},
        {"letter": "C", "header": "Deaths"},
    ],
    "rows": [
        {"row": 76, "cells": ["Construction", "2024/25r", "18"]},
        {"row": 77, "cells": ["Agriculture", "2024/25r", "23"]},
    ],
    "more": False,
}


async def test_a_sheet_is_proved_by_its_rows_and_the_cells_the_claim_repeats(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    asked: list[dict] = []

    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.append(payload)
        return SimpleNamespace(
            answers={
                name: NoulAnswer(type="noul", noul=0.9 if "Construction" in text else 0.1)
                for name, text in payload["state"].items()
                if name != "claim"
            }
        )

    monkeypatch.setattr(proof, "decide", SimpleNamespace(ainvoke=decide))
    monkeypatch.setattr(proof, "rows", AsyncMock(side_effect=AssertionError))
    monkeypatch.setattr(proof, "bill_answer", AsyncMock())
    monkeypatch.setattr(proof, "messages", SimpleNamespace(update_one=AsyncMock()))
    citation = {"n": 1, "chunk_id": None, "worksheet": "Table 1", "excerpts": [SHEET]}
    content = "In 2024/25, 18 construction workers died [1]."
    proofs = await proof.prove({**ANSWER, "citations": [citation], "content": content})
    # The year cell carries a revision mark the claim leaves out, so only whole matches count.
    assert proofs == [
        {"source": 1, "quotes": [], "rows": [[0, 0]], "cells": [[0, 0, 0], [0, 0, 2]]}
    ]
    assert asked[0]["state"]["sentence_1"] == "Industry: Construction; Year: 2024/25r; Deaths: 18"
