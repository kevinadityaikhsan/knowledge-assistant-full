"""The sentences of a cited passage marked as proof of an answer's claims."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import proof
from knowledge_assistant.decisions import NoulAnswer


def _stored(*parts: tuple[str, str]) -> list[dict]:
    return [
        {"kind": kind, "label": "", "text": text, "block": n}
        for n, (kind, text) in enumerate(parts)
    ]


STORED = _stored(
    ("heading", "Leave"),
    ("paragraph", "Staff get 25 days."),
    ("paragraph", "Managers, e.g. team leads, approve them."),
    ("row", "| Role | Days |"),
    ("row", "| Intern | 12 |"),
    ("paragraph", "12"),
    ("paragraph", "²²"),
)
ANSWER = {
    "_id": ObjectId(),
    "chatroom_id": ObjectId(),
    "citations": [
        {"n": 1, "chunk_id": "a"},
        {"n": 2, "chunk_id": "b", "worksheet": "Sheet1"},
    ],
}


def test_a_passage_states_its_worded_statements_and_a_heading_reads_as_one() -> None:
    assert proof.statements(STORED) == [
        "# Leave",
        "Staff get 25 days.",
        "Managers, e.g. team leads, approve them.",
        "| Role | Days |",
        "| Intern | 12 |",
    ]


def test_a_long_table_row_splits_into_the_lines_of_its_cells() -> None:
    row = f"| Falls | Keep floors dry.<br>Use a ladder. {'Check it weekly. ' * 10}|"
    found = proof.statements(_stored(("row", row)))
    assert found[:2] == ["Falls", "Keep floors dry."]
    assert found[2].startswith("Use a ladder. Check it weekly.")


def test_a_grouped_figure_states_a_value_without_a_word_and_repeats_count_once() -> None:
    stored = _stored(
        ("paragraph", "1,250"), ("paragraph", "Report it."), ("paragraph", "Report it.")
    )
    assert proof.statements(stored) == ["1,250", "Report it."]


def test_a_quote_carries_the_words_around_it_at_each_place_it_stands() -> None:
    stored = _stored(
        ("paragraph", "Reports help employers avoid work-related deaths."),
        ("heading", "What must be **reported**?"),
        ("heading", "Deaths"),
        ("row", "| All deaths | 126 |"),
        ("heading", "Deaths"),
    )
    assert proof.quoted(stored, ["# Deaths"]) == [
        {
            "text": "# Deaths",
            "before": " deaths. What must be reported ?",
            "after": "All deaths 126 Deaths",
        },
        {"text": "# Deaths", "before": "reported ? Deaths All deaths 126", "after": ""},
    ]


def test_a_question_is_no_statement() -> None:
    stored = _stored(
        ("heading", "What must be reported?"),
        ("paragraph", "Deaths must be reported."),
        ("paragraph", "**Who reports them?**"),
    )
    assert proof.statements(stored) == ["Deaths must be reported."]


def test_a_word_is_two_letters_in_a_row_in_any_script() -> None:
    assert [proof.worded(text) for text in ("²²", "12.5", "किया", "雇用", "a1")] == [
        False,
        False,
        True,
        True,
        False,
    ]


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
    held = json.dumps(STORED)
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[{"statements": held}]))
    monkeypatch.setattr(proof, "decide", judged(asked))
    monkeypatch.setattr(proof, "bill_answer", billed)
    monkeypatch.setattr(proof, "messages", SimpleNamespace(update_one=stored))
    answer = {**ANSWER, "content": "Leave is 25 days [1]. Again [1][1]. See the sheet [2]."}
    proofs = await proof.prove(answer)
    quote = {
        "text": "Staff get 25 days.",
        "before": "Leave",
        "after": "Managers, e.g. team leads, appro",
    }
    assert proofs == [
        {"source": 1, "quotes": [quote]},
        {"source": 1, "quotes": [quote]},
        {"source": 1, "quotes": [quote]},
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
    quote = {"text": "Staff get 25 days.", "before": "Leave", "after": ""}
    kept = [{"source": 1, "quotes": [quote]}]
    assert await proof.prove({**ANSWER, "content": "x [1]", "proofs": kept}) == kept


async def test_a_passage_that_is_gone_has_no_proof(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(proof, "rows", AsyncMock(return_value=[]))
    monkeypatch.setattr(proof, "bill_answer", AsyncMock())
    monkeypatch.setattr(proof, "messages", SimpleNamespace(update_one=AsyncMock()))
    assert await proof.prove({**ANSWER, "content": "Leave [1] and [3]"}) == [
        {"source": 1, "quotes": []},
        {"source": 3, "quotes": []},
    ]
