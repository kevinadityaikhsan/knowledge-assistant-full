"""The sentences of a cited passage marked as proof of an answer's claims."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from bson import ObjectId

from knowledge_assistant.chat import proof
from knowledge_assistant.decisions import NoulAnswer


def _stored(*parts: tuple[str, ...]) -> list[dict]:
    return [
        {"kind": kind, "label": "", "text": text, "block": n}
        | ({"titles": list(titles)} if titles else {})
        for n, (kind, text, *titles) in enumerate(parts)
    ]


STORED = _stored(
    ("heading", "Leave"),
    ("paragraph", "Staff get 25 days."),
    ("paragraph", "Managers, e.g. team leads, approve them."),
    ("row", "<tr><th>Role</th><th>Days</th></tr>"),
    ("row", "<tr><td>Intern</td><td>12</td></tr>"),
    ("row", "<tr><td>12</td><td>15</td></tr>"),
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
    # The letters of a row's marks are no words, so a row of figures alone states nothing.
    assert proof.statements(STORED) == [
        "<h1>Leave</h1>",
        "Staff get 25 days.",
        "Managers, e.g. team leads, approve them.",
        "<tr><th>Role</th><th>Days</th></tr>",
        "<tr><td>Intern</td><td>12</td></tr>",
    ]


def test_a_row_is_one_statement_unless_a_cell_of_it_says_several_things() -> None:
    lines = f"Keep floors dry.<br>Use a ladder. {'Check it weekly. ' * 10}"
    row = f"<tr><td>Falls</td><td>{lines}</td><td>Daily</td></tr>"
    assert proof.statements(_stored(("row", row))) == [row]
    divided = _stored(("row", row))
    divided[0]["parts"] = {"1": [["", "Keep floors dry."], ["1.", "Use a <b>ladder</b>."]]}
    assert proof.statements(divided) == ["Falls", "Keep floors dry.", "1. Use a ladder.", "Daily"]


def test_a_figure_alone_states_nothing_and_repeats_count_once() -> None:
    stored = _stored(
        ("paragraph", "1,250"), ("paragraph", "Report it."), ("paragraph", "Report it.")
    )
    assert proof.statements(stored) == ["Report it."]


def test_a_quote_carries_the_words_around_it_at_each_place_it_stands() -> None:
    stored = _stored(
        ("paragraph", "Reports help employers avoid work-related deaths."),
        ("heading", "What must be <b>reported</b>?"),
        ("heading", "Deaths"),
        ("row", "<tr><td>All deaths</td><td>126</td></tr>"),
        ("heading", "Deaths"),
    )
    assert proof.quoted(stored, ["<h1>Deaths</h1>"]) == [
        {
            "text": "Deaths",
            "before": "d deaths. What must be reported?",
            "after": "All deaths 126 Deaths",
            "unconfirmed": False,
            "page": None,
        },
        {
            "text": "Deaths",
            "before": " reported? Deaths All deaths 126",
            "after": "",
            "unconfirmed": False,
            "page": None,
        },
    ]


def test_a_quote_shows_the_signs_its_page_prints_and_no_marks() -> None:
    row = (
        "<tr><td>|Z| above 2</td>"
        f"<td><b>Stop</b> at &gt;3 x ULN.<br>Give 2*500 mg. {'Check it. ' * 14}</td></tr>"
    )
    stored = _stored(
        ("paragraph", "&gt; 5 mg: call <b>the doctor</b>."),
        ("row", "<tr><td>Ada / Tidak *)</td><td>&lt;ULN<br>daily</td></tr>"),
        ("row", row),
    )
    held = ["<b>Stop</b> at &gt;3 x ULN.", f"Give 2*500 mg. {'Check it. ' * 14}"]
    stored[2]["parts"] = {"1": [["", text] for text in held]}
    proven = proof.statements(stored)
    assert [quote["text"] for quote in proof.quoted(stored, proven)][:5] == [
        "> 5 mg: call the doctor.",
        "Ada / Tidak *) <ULN daily",
        "|Z| above 2",
        "Stop at >3 x ULN.",
        f"Give 2*500 mg. {'Check it. ' * 14}".strip(),
    ]


def test_a_question_is_judged_like_any_statement() -> None:
    stored = _stored(("paragraph", "Deaths must be reported."), ("paragraph", "Who reports them?"))
    assert proof.statements(stored) == ["Deaths must be reported.", "Who reports them?"]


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
        said = {name: q["instructions"]["sentence"] for name, q in payload["questions"].items()}
        chances = {name: 0.9 if "25" in said[name] else 0.6 for name in SENTENCES}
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
        "unconfirmed": False,
        "page": None,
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
    # Each sentence is judged alone, as one that reads its neighbours takes on what they say.
    assert asked[0]["state"] == {"claim": "Leave is 25 days"}
    assert asked[0]["questions"]["sentence_2"]["instructions"]["sentence"] == "Staff get 25 days."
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


def test_a_cell_is_judged_under_its_titles_and_marked_alone() -> None:
    stored = _stored(
        ("row", "<tr><th>Drug</th><th>CRRT</th></tr>"),
        ("cell", "600 mg Q12h", "Linezolid (PO/IV)", "CRRT"),
        ("cell", "200 mg", "Doxycycline", "CRRT"),
    )
    said = "Linezolid (PO/IV) · CRRT: 600 mg Q12h"
    assert proof.statements(stored)[1:] == [said, "Doxycycline · CRRT: 200 mg"]
    assert proof.quoted(stored, [said]) == [
        {
            "text": "600 mg Q12h",
            "before": "Drug CRRT",
            "after": "200 mg",
            "unconfirmed": False,
            "page": None,
        }
    ]


def test_a_proven_statement_says_whether_its_block_is_unconfirmed() -> None:
    stored = _stored(("paragraph", "COPD 36%"), ("paragraph", "Asthma 19%"))
    stored[0]["unconfirmed"] = True
    assert [q["unconfirmed"] for q in proof.quoted(stored, ["COPD 36%", "Asthma 19%"])] == [
        True,
        False,
    ]


def test_a_row_without_its_own_title_is_judged_with_its_column_titles_and_marked_whole() -> None:
    row = "<tr><td>Injury</td><td>28%</td></tr>"
    cells = [
        {"text": "Injury", "titles": ["Type of incident"]},
        {"text": "28%", "titles": ["Share"]},
    ]
    stored = [{"kind": "row", "label": "", "text": row, "block": 0, "titles": [], "cells": cells}]
    assert proof.statements(stored) == ["Type of incident: Injury · Share: 28%"]
    assert [q["text"] for q in proof.quoted(stored, proof.statements(stored))] == ["Injury 28%"]


def test_a_proven_statement_is_quoted_on_the_page_that_prints_it() -> None:
    stored = _stored(("paragraph", "It could result in:"), ("item", "a leak;"))
    stored[0]["page"], stored[1]["page"] = 3, 4
    assert [q["page"] for q in proof.quoted(stored, ["It could result in:", "a leak;"])] == [3, 4]
