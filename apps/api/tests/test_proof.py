"""The sentences of a cited passage marked as proof of an answer's claims."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import proof
from knowledge_assistant.decisions import NoulAnswer

PASSAGE = """# Leave
Staff get 25 days. Managers, e.g. team leads, approve them.

| Role | Days |
|---|---|
| Intern | 12 |

12

²²"""
ANSWER = {
    "_id": ObjectId(),
    "chatroom_id": ObjectId(),
    "citations": [
        {"n": 1, "chunk_id": "a"},
        {"n": 2, "chunk_id": "b", "worksheet": "Sheet1"},
    ],
}


def test_a_passage_splits_into_sentences_and_rows_without_page_numbers_or_marks() -> None:
    assert proof.statements(PASSAGE) == [
        "# Leave",
        "Staff get 25 days.",
        "Managers, e.g. team leads, approve them.",
        "| Role | Days |",
        "| Intern | 12 |",
    ]


def test_a_long_table_row_splits_into_the_lines_of_its_cells() -> None:
    row = f"| Falls | Keep floors dry.<br>Use a ladder. {'Check it weekly. ' * 10}|"
    assert proof.statements(row)[:3] == ["Falls", "Keep floors dry.", "Use a ladder."]


def test_a_paragraph_wrapped_over_lines_reads_as_one_line() -> None:
    passage = """Report absences to the Health and Safety
Executive within seven days. Keep a record.
a) each month
b) by name"""
    assert proof.statements(passage) == [
        "Report absences to the Health and Safety Executive within seven days.",
        "Keep a record.",
        "each month",
        "by name",
    ]


def test_a_statement_leaves_out_the_label_a_page_can_draw_apart_from_its_words() -> None:
    passage = (
        "## 2. Absence\n\n1. Rates fell — 4\n\n**69.** Consent is not needed.\n\n■■ treatment\n\n"
        "(1) Laporan dibuat tertulis.\n\n(b) by name"
    )
    assert proof.statements(passage) == [
        "## Absence",
        "Rates fell — 4",
        "Consent is not needed.",
        "treatment",
        "Laporan dibuat tertulis.",
        "by name",
    ]


def test_a_figure_on_its_own_line_stays_with_the_words_it_counts() -> None:
    passage = "## Injuries\n\n**126**  \nWorkers killed in 2025/26.\n\n12"
    assert proof.statements(passage) == ["## Injuries", "**126** Workers killed in 2025/26."]


def test_a_question_is_no_statement() -> None:
    passage = "## What must be reported?\nDeaths must be reported. **Who reports them?**"
    assert proof.statements(passage) == ["Deaths must be reported."]


def test_each_marker_cites_the_words_before_it() -> None:
    answer = "Leave is 25 days [1]. Your manager approves it [1][2].\n- Ask HR [3]\n[2] alone"
    assert proof.claims(answer) == [
        (1, "Leave is 25 days"),
        (1, "Your manager approves it"),
        (2, "Your manager approves it"),
        (3, "- Ask HR"),
        (2, "- Ask HR"),
    ]


def test_a_marker_after_a_list_cites_the_list_and_its_lead_in() -> None:
    answer = "Leave is 25 days [1].\n\nThe inspector uses:\n\n- form II;\n- form III. [2][3]"
    assert proof.claims(answer)[1:] == [
        (2, "The inspector uses:\n\n- form II;\n- form III."),
        (3, "The inspector uses:\n\n- form II;\n- form III."),
    ]


def judged(asked: list[dict]):
    async def decide(payload: dict, config: dict) -> SimpleNamespace:
        asked.append(payload)
        chances = {name: 0.9 if "25" in payload["state"][name] else 0.6 for name in SENTENCES}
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
