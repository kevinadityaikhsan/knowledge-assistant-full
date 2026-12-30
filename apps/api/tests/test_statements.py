"""A passage's blocks, the check on the model's statements, and the split stage around them."""

import html
import json
import re
from collections.abc import Iterator
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.aliases import ALIASES
from knowledge_assistant.clients.llm import REASKS, Refused
from knowledge_assistant.indexing import statements
from knowledge_assistant.indexing.statements import (
    Block,
    Pointed,
    Split,
    Statement,
    aligned,
    blocks,
)
from knowledge_assistant.lineage import acting
from knowledge_assistant.shared.html import PAGE_BREAK, printed
from knowledge_assistant.usage.tracker import UsageTracker


def test_html_decides_the_blocks_and_a_line_break_stays_inside_one() -> None:
    text = (
        "<h1>Leave</h1><p>Staff get 25 days\nof leave.</p><ul><li>- Ask HR</li></ul>"
        "<ol><li>3. Sign it</li></ol><p>‘A quote.’<br/>Jane Doe, Chair</p>"
        "<table><thead><tr><th>Role</th><th>Days</th></tr></thead>"
        "<tbody><tr><td>Intern</td><td>12</td></tr></tbody></table>"
    )
    assert [(b["kind"], b["text"]) for b in blocks(text)] == [
        ("heading", "Leave"),
        ("paragraph", "Staff get 25 days\nof leave."),
        ("item", "- Ask HR"),
        ("item", "3. Sign it"),
        ("paragraph", "‘A quote.’<br/>Jane Doe, Chair"),
        ("row", "<tr><th>Role</th><th>Days</th></tr>"),
        ("row", "<tr><td>Intern</td><td>12</td></tr>"),
    ]


@pytest.mark.parametrize(
    "printed",
    [
        ">5 mg: call the doctor.",
        "> ULN: repeat the test.",
        "- >=18 years",
        "<name> signs here.",
        r"\\fs01\HR\Forms",
        "See 5[2](a).",
        "**Not** bold: 2*500 mg",
    ],
)
def test_a_printed_sign_opens_no_block_and_stays_in_its_statement(printed: str) -> None:
    written = html.escape(printed, quote=False)
    assert blocks(f"<p>{written}</p>") == [{"kind": "paragraph", "text": written}]
    assert _cut(written, _said(("", written))) == [("", written)]


def test_a_row_is_the_whole_row_its_table_holds() -> None:
    rows = [
        "<tr><td>|Z| score</td><td>&gt;2</td></tr>",
        "<tr><td>ALT</td><td>&lt;ULN</td><td>see note</td></tr>",
    ]
    found = blocks(f"<p>Limits:</p><table><tbody>{''.join(rows)}</tbody></table>")
    assert [b["text"] for b in found] == ["Limits:", *rows]


def _said(*parts: tuple[str, str]) -> list[Statement]:
    return [Statement(label=label, text=text, leads=False) for label, text in parts]


def _cut(block: str, said: list[Statement]) -> list[tuple[str, str]] | None:
    """The block's own labels and texts of the statements, or None where they fail the check."""
    found = aligned(block, said)
    return None if found is None else [(label, text) for label, text, _ in found]


def test_statements_are_cut_from_the_block_itself() -> None:
    block = "Report it at once.<br/>■ Keep a record."
    said = _said(("", "Report it at once."), ("■", "Keep a record."))
    assert _cut(block, said) == [("", "Report it at once."), ("■", "Keep a record.")]


def test_markup_moved_or_dropped_does_not_fail_the_match() -> None:
    bold = "<b>B. Informasi kecelakaan</b><br/>(Kejadian Kebakaran)"
    said = _said(("B.", "<b>Informasi kecelakaan</b>"), ("", "(Kejadian Kebakaran)"))
    assert _cut(bold, said) == [("B.", "Informasi kecelakaan"), ("", "(Kejadian Kebakaran)")]
    notes = "<sup>11</sup> See the plans.<br/><sup>12</sup> https://example.org/a"
    said = _said(("11", "See the plans."), ("12", "https://example.org/a"))
    assert _cut(notes, said) == [("11", "See the plans."), ("12", "https://example.org/a")]


def test_markup_the_block_holds_unseen_may_be_copied_or_left_out() -> None:
    block = "Take <b>2*500 mg</b><sup>a</sup> as form 3 says. Then sign."
    copied = _said(("", "Take <b>2*500 mg</b><sup>a</sup> as form 3 says."), ("", "Then sign."))
    shown = _said(("", "Take 2*500 mga as form 3 says."), ("", "Then sign."))
    expected = [("", "Take <b>2*500 mg</b><sup>a</sup> as form 3 says."), ("", "Then sign.")]
    assert _cut(block, copied) == expected
    assert _cut(block, shown) == expected
    assert _cut(block, _said(("", "Take 2500 mga as form 3 says. Then sign."))) is None


def test_a_sign_written_as_html_writes_it_may_be_copied_either_way() -> None:
    block = "&gt; ULN: repeat the test. Then call<br/>&gt; 3 doctors."
    expected = [("", "&gt; ULN: repeat the test."), ("", "Then call<br/>&gt; 3 doctors.")]
    for sign in (">", "&gt;"):
        said = _said(("", f"{sign} ULN: repeat the test."), ("", f"Then call {sign} 3 doctors."))
        assert _cut(block, said) == expected
    assert _cut(block, _said(("", "ULN: repeat the test. Then call > 3 doctors."))) is None


def test_a_statement_keeps_the_emphasis_that_wraps_it_whole() -> None:
    block = "<b>£24.6 billion</b><br/>Annual costs in <b>2024/25</b>."
    said = _said(("", "£24.6 billion"), ("", "Annual costs in 2024/25."))
    assert _cut(block, said) == [
        ("", "<b>£24.6 billion</b>"),
        ("", "Annual costs in <b>2024/25</b>."),
    ]
    note = _said(("", "Estimates from the cost model."))
    assert _cut("<i>Estimates from the cost model.</i>", note) == [
        ("", "<i>Estimates from the cost model.</i>")
    ]


def test_a_statement_holds_whole_every_element_it_opens_or_closes() -> None:
    tile = "<b>1.8 million</b><br/>Workers ill in 2025/26.<sup>1</sup>"
    assert _cut(tile, _said(("", "1.8 million Workers ill in 2025/26.1"))) == [("", tile)]
    across = "<b>Report it. Keep it.</b>"
    said = _said(("", "Report it."), ("", "Keep it."))
    assert _cut(across, said) == [("", "<b>Report it.</b>"), ("", "Keep it.")]


def test_a_blank_of_underscores_is_text() -> None:
    block = "Nama : a. ______ Umur : ____ tahun"
    said = _said(("", "Nama : a. ______"), ("", "Umur : ____ tahun"))
    assert _cut(block, said) == [("", "Nama : a. ______"), ("", "Umur : ____ tahun")]


def test_changed_or_missing_words_fail_the_check() -> None:
    assert _cut("Report it at once.", _said(("", "Report it now."))) is None
    assert _cut("Report it. Keep it.", _said(("", "Report it."))) is None
    assert _cut("Report it.", _said(("1.", "Report it."))) is None


def _point(first: int, word: str, label: int = 0) -> Pointed:
    return Pointed(first=first, first_word=word, label=label, leads=False)


def _first(numbered: str) -> str:
    """The first word of a block as the model reads it numbered, its markup aside."""
    return re.sub(r"<[^>]*>", "", numbered).split("⟨1⟩")[0].removeprefix("⟨0⟩").split()[0]


def _pointing(parts: list) -> list[Pointed]:
    """The pointers to statements given as the words a model meant, or the pointers themselves."""
    if parts and isinstance(parts[0], Pointed):
        return parts
    pointed, at = [], 0
    for label, text in parts:
        labelled = len(statements._words(label))
        pointed.append(_point(at, printed(label or text).split()[0], labelled))
        at += labelled + len(statements._words(text))
    return pointed


def _model(*answers: dict[int, list[tuple[str, str]]]):
    """A split model answering these block ids in turn with their statements, any other whole."""
    asked: list[list[int]] = []
    replies = iter(answers)

    async def ainvoke(messages: list, config: dict) -> Split:
        blocks = json.loads(messages[1][1])["blocks"]
        asked.append([b["id"] for b in blocks])
        reply = {b["id"]: [_point(0, _first(b["words"]))] for b in blocks}
        reply |= {n: _pointing(parts) for n, parts in next(replies, {}).items()}
        return Split(blocks=[Block(id=n, statements=pointed) for n, pointed in reply.items()])

    model = SimpleNamespace(ainvoke=ainvoke)
    return SimpleNamespace(with_structured_output=lambda *_, **__: model), asked


@pytest.fixture(autouse=True)
def run() -> Iterator[None]:
    """Each test divides its passages in one indexing run, as the split stage does."""
    with acting("split-run"):
        yield


@pytest.fixture
def kept(monkeypatch: pytest.MonkeyPatch) -> AsyncMock:
    keep = AsyncMock()
    monkeypatch.setattr(statements, "keep_statements", keep)
    return keep


async def _split(monkeypatch, chunks: list[dict], earlier: list[dict], *answers) -> list:
    model, asked = _model(*answers)
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: model)
    await statements.split(chunks, earlier, UsageTracker(), AsyncMock())
    return asked


async def test_a_passage_is_split_once_and_held_on_its_chunk(
    monkeypatch, kept, lineage_records: dict
) -> None:
    chunk = {
        "id": "a",
        "seq": 0,
        "text": "<h2>Leave</h2><ol><li>1. Staff rest. Managers sign.</li></ol>"
        "<table><tr><th>A</th><th>B</th></tr></table>",
    }
    reply = {0: [("", "Leave")], 1: [("1.", "Staff rest."), ("", "Managers sign.")]}
    asked = await _split(monkeypatch, [chunk], [], reply)
    assert asked == [[0, 1]]
    assert [(s["kind"], s["label"], s["text"]) for s in json.loads(chunk["statements"])] == [
        ("heading", "", "Leave"),
        ("item", "1.", "Staff rest."),
        ("item", "", "Managers sign."),
        ("row", "", "<tr><th>A</th><th>B</th></tr>"),
    ]
    kept.assert_awaited_once_with([chunk])
    assert lineage_records["answers"].rows[chunk["statements_answer"]]["task"] == "split"
    # The same request on a retry is answered by its kept answer, unless its model changed.
    assert await _split(monkeypatch, [chunk], []) == []
    moved = ALIASES["split"]._replace(model="openai/another-model")
    monkeypatch.setitem(ALIASES, "split", moved)
    assert await _split(monkeypatch, [chunk], [], reply) == [[0, 1]]


@pytest.mark.parametrize(
    "pointed",
    [
        [_point(0, "Keep"), _point(9, "it.")],
        [_point(2, "Sign"), _point(0, "Keep")],
        [_point(0, "Keep", 4)],
        [_point(0, "Keep"), _point(3, "Sign")],
    ],
    ids=["past its words", "backwards", "a label with no words after it", "a word misnumbered"],
)
async def test_a_division_pointing_past_its_words_fails_its_passage_once_asked_to_its_bound(
    monkeypatch, kept, pointed: list[Pointed]
) -> None:
    chunk = {"id": "a", "seq": 4, "text": "<p>Report it.</p><p>Keep it. Sign it.</p>"}
    model, asked = _model(*[{1: pointed}] * (1 + REASKS))
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: model)
    with pytest.raises(Refused, match="^Passage 4: the division of 1 blocks failed its checks"):
        await statements.split([chunk], [], UsageTracker(), AsyncMock())
    # The model is asked again up to its bound, and nothing of the passage is kept.
    assert asked == [[0, 1]] * (1 + REASKS) and "statements" not in chunk
    kept.assert_not_awaited()


def test_each_word_is_read_by_its_number_and_code_cuts_the_block_s_own_text() -> None:
    block = f"<b>1.</b> Report it at once.<sup>4</sup> Use of{PAGE_BREAK}goggles. Sign it."
    # A footnote mark stays in its word, and a page break parts two words as a space does.
    assert statements._numbered(block) == (
        "<b>⟨0⟩1.</b> ⟨1⟩Report ⟨2⟩it ⟨3⟩at ⟨4⟩once.<sup>4</sup> "
        "⟨5⟩Use ⟨6⟩of ⟨7⟩goggles. ⟨8⟩Sign ⟨9⟩it."
    )
    pointed = [_point(0, "1.", 1), _point(5, "Use"), _point(8, "Sign")]
    assert aligned(block, statements._cut(block, pointed)) == [
        ("1.", "Report it at once.<sup>4</sup>", False),
        ("", f"Use of{PAGE_BREAK}goggles.", False),
        ("", "Sign it.", False),
    ]


async def test_a_block_the_compared_edition_holds_keeps_its_statements(monkeypatch, kept) -> None:
    old = {"text": "<p>Report it. Keep it.</p><p>Old rule.</p>"}
    old["statements"] = json.dumps(
        [
            {"kind": "paragraph", "label": "", "text": "Report it.", "block": 0, "leads": False},
            {"kind": "paragraph", "label": "", "text": "Keep it.", "block": 0, "leads": False},
            {"kind": "paragraph", "label": "", "text": "Old rule.", "block": 1, "leads": False},
        ]
    )
    chunk = {"id": "a", "seq": 0, "text": "<p>New rule.</p><p>Report it. Keep it.</p>"}
    asked = await _split(monkeypatch, [chunk], [old], {0: [("", "New rule.")]})
    assert asked == [[0]]
    found = [(s["text"], s["block"]) for s in json.loads(chunk["statements"])]
    assert found == [("New rule.", 0), ("Report it.", 1), ("Keep it.", 1)]


async def test_only_a_block_printed_alike_keeps_the_earlier_division(monkeypatch, kept) -> None:
    old = {"text": "<ol><li>3. Report it.\n   Keep it.</li></ol>"}
    old["statements"] = json.dumps(
        [
            {"kind": "item", "label": "3.", "text": "Report it.", "block": 0, "leads": False},
            {"kind": "item", "label": "", "text": "Keep it.", "block": 0, "leads": False},
        ]
    )
    chunk = {"id": "a", "seq": 0, "text": "<ol><li>3. Report <b>it</b>. Keep it.</li></ol>"}
    assert await _split(monkeypatch, [chunk], [old]) == []
    found = [(s["label"], s["text"]) for s in json.loads(chunk["statements"])]
    assert found == [("3.", "Report <b>it</b>."), ("", "Keep it.")]
    # A renumbered block or one with a word put before it is divided afresh by the model.
    for text in ("4. Report it. Keep it.", "No 3. Report it. Keep it."):
        chunk = {"id": "a", "seq": 0, "text": f"<ol><li>{text}</li></ol>"}
        assert await _split(monkeypatch, [chunk], [old]) == [[0]]


async def test_a_worksheet_passage_takes_its_blocks_as_statements(monkeypatch, kept) -> None:
    rows = "<tr><td>Injury claims</td></tr>\n<tr><td>1</td><td>Claims by region</td></tr>"
    text = f"<h1>Contents</h1>\n<table>\n{rows}\n</table>\n<p>Note: (1) Provisional.</p>"
    chunk = {"id": "a", "seq": 0, "kind": "text", "worksheet": "Contents", "text": text}
    # Only its value cells holding words are asked, as the model divides running text.
    assert await _split(monkeypatch, [chunk], []) == [[4, 5]]
    assert [(s["kind"], s["text"]) for s in json.loads(chunk["statements"])] == [
        ("heading", "Contents"),
        ("row", "<tr><td>Injury claims</td></tr>"),
        ("row", "<tr><td>1</td><td>Claims by region</td></tr>"),
        ("paragraph", "Note: (1) Provisional."),
    ]


CONTROLS = (
    "<table><tr><th>Hazard</th><th>Controls</th></tr>"
    "<tr><td>Electrical</td><td>• Low-voltage 24 V hand lamps used.<br/>• Testing carried out "
    "annually.</td></tr></table>"
)
DIVIDED = [("•", "Low-voltage 24 V hand lamps used."), ("•", "Testing carried out annually.")]


async def test_a_cell_that_says_several_things_is_divided_on_its_rows_first_statement(
    monkeypatch, kept
) -> None:
    chunk = {"id": "a", "seq": 0, "text": CONTROLS}
    assert await _split(monkeypatch, [chunk], [], {3: DIVIDED}) == [[2, 3]]
    found = json.loads(chunk["statements"])
    assert [s["block"] for s in found] == [0, 1]
    assert found[1]["parts"] == {"1": [[*part, False] for part in DIVIDED]}
    assert "parts" not in found[0]


async def test_a_cell_whose_division_points_past_its_words_fails_once_asked_to_its_bound(
    monkeypatch, kept
) -> None:
    stray = {3: [_point(0, "•", 1), _point(99, "•", 1)]}
    chunk = {"id": "a", "seq": 0, "text": CONTROLS}
    with pytest.raises(Refused, match="^Passage 0: "):
        await _split(monkeypatch, [chunk], [], *[stray] * (1 + REASKS))


async def test_a_cell_an_earlier_edition_divided_is_divided_as_it_was(monkeypatch, kept) -> None:
    old = {"id": "o", "seq": 0, "text": CONTROLS}
    await _split(monkeypatch, [old], [], {3: DIVIDED})
    chunk = {"id": "a", "seq": 0, "text": CONTROLS.replace("Electrical", "Electric")}
    assert await _split(monkeypatch, [chunk], [old]) == [[2]]
    assert json.loads(chunk["statements"])[1]["parts"] == {
        "1": [[*part, False] for part in DIVIDED]
    }


TITLED = (
    "<table><thead><tr><th>Drug</th><th>30-49 ml/min</th><th>CRRT</th></tr></thead>"
    '<tbody><tr><th scope="rowgroup" colspan="3">Linezolid (PO/IV)</th></tr>'
    '<tr><th scope="row">Adults</th><td>600 mg Q12h</td><td>600 mg<sup>4</sup></td></tr>'
    "</tbody></table>"
)


async def test_a_titled_tables_values_are_statements_under_their_titles(monkeypatch, kept) -> None:
    chunk = {"id": "a", "seq": 0, "text": TITLED}
    assert await _split(monkeypatch, [chunk], []) == [[3, 4]]
    found = json.loads(chunk["statements"])
    assert [(s["kind"], printed(s["text"]), s.get("titles")) for s in found] == [
        ("row", "Drug 30-49 ml/min CRRT", None),
        ("row", "Linezolid (PO/IV)", None),
        ("cell", "600 mg Q12h", ["Linezolid (PO/IV)", "Adults", "30-49 ml/min"]),
        ("cell", "600 mg⁴", ["Linezolid (PO/IV)", "Adults", "CRRT"]),
    ]
    assert found[3]["text"] == "600 mg<sup>4</sup>"


async def test_a_row_without_its_own_title_stays_one_statement_read_under_its_titles(
    monkeypatch, kept
) -> None:
    # A value says whose it is only through a title in its own row, so here the row is the entry.
    row = "<tr><td>Injury</td><td>28%</td></tr>"
    text = f"<table><tr><th>Type of incident</th><th>Share</th></tr>{row}</table>"
    chunk = {"id": "a", "seq": 0, "text": text}
    assert await _split(monkeypatch, [chunk], []) == [[2]]
    found = json.loads(chunk["statements"])[1]
    assert (found["kind"], found["text"]) == ("row", row)
    assert statements.said(found) == "Type of incident: Injury · Share: 28%"


async def test_a_row_whose_values_have_no_titles_stays_one_statement(monkeypatch, kept) -> None:
    # A value states something only with the words that say what it counts.
    row = "<tr><td>1</td><td>Claims by region</td></tr>"
    chunk = {"id": "a", "seq": 0, "text": f"<table>{row}</table>"}
    assert await _split(monkeypatch, [chunk], []) == [[1]]
    assert [(s["kind"], s["text"]) for s in json.loads(chunk["statements"])] == [("row", row)]


async def test_worksheet_rows_are_not_split(monkeypatch, kept) -> None:
    chunk = {"id": "a", "seq": 0, "kind": "rows", "text": "A2=Taxi"}
    assert await _split(monkeypatch, [chunk], []) == []
    assert "statements" not in chunk


def test_a_chunk_without_statements_fails_loudly() -> None:
    with pytest.raises(ValueError, match="Passage 3 holds no statements"):
        statements.stored({"seq": 3, "text": "Report it."})


def test_a_block_two_earlier_passages_hold_keeps_one_set_of_statements() -> None:
    held = json.dumps(
        [{"kind": "paragraph", "label": "", "text": "Sign in.", "block": 0, "leads": False}]
    )
    chunks = [{"text": "<p>Sign in.</p>", "statements": held}] * 2
    assert statements.earlier_blocks(chunks)["Signin."] == _said(("", "Sign in."))


async def test_a_statement_says_whether_its_block_is_unconfirmed(monkeypatch, kept) -> None:
    chunk = {"id": "a", "seq": 0, "text": TITLED, "unconfirmed": [2]}
    await _split(monkeypatch, [chunk], [])
    found = json.loads(chunk["statements"])
    assert [(s["kind"], s["unconfirmed"]) for s in found] == [
        ("row", False),
        ("row", False),
        ("cell", True),
        ("cell", True),
    ]


async def test_a_statement_names_the_page_that_prints_it(monkeypatch, kept) -> None:
    text = "<p>It could result in:</p><ul><li>a leak;</li></ul>"
    chunk = {"id": "a", "seq": 0, "text": text, "page_start": 3, "page_end": 4, "carried": [1]}
    await _split(monkeypatch, [chunk], [], {0: [("", "It could result in:")], 1: [("", "a leak;")]})
    assert [s["page"] for s in json.loads(chunk["statements"])] == [3, 4]


def test_a_statement_keeps_whether_the_model_read_it_as_a_lead_in() -> None:
    said = [
        Statement(label="", text="Waktu Kejadian", leads=True),
        Statement(label="", text="Hari: ....", leads=False),
    ]
    assert aligned("Waktu Kejadian<br>Hari: ....", said) == [
        ("", "Waktu Kejadian", True),
        ("", "Hari: ....", False),
    ]


async def test_a_refused_division_is_asked_again_with_its_faults_and_answer(
    monkeypatch, kept
) -> None:
    monkeypatch.setattr(statements.settings, "app_env", "production")
    sent: list[list] = []
    answers = iter([[_point(0, "Keep"), _point(3, "Sign")], [_point(0, "Keep"), _point(2, "Sign")]])

    async def ainvoke(messages: list, config: dict) -> Split:
        sent.append(messages)
        return Split(blocks=[Block(id=0, statements=next(answers))])

    model = SimpleNamespace(ainvoke=ainvoke)
    shaped = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: shaped)
    chunk = {"id": "a", "seq": 0, "text": "<p>Keep it. Sign it.</p>"}
    await statements.split([chunk], [], UsageTracker(), AsyncMock())
    assert [s["text"] for s in json.loads(chunk["statements"])] == ["Keep it.", "Sign it."]
    # The retry holds the refused answer and the check's words, so it puts that fault right.
    (_, refused), (_, correction) = sent[1][2:]
    assert json.loads(refused)["blocks"][0]["statements"][1]["first"] == 3
    assert "word 3 is 'it.', not 'Sign'" in correction


async def test_a_repair_answers_only_the_refused_block_and_the_others_stand(
    monkeypatch, kept
) -> None:
    sent: list[list] = []
    report = [_point(0, "Report")]
    answers = iter(
        [
            [Block(id=0, statements=report), Block(id=1, statements=[_point(0, "Sign")])],
            [Block(id=1, statements=[_point(0, "Keep"), _point(2, "Sign")])],
        ]
    )

    async def ainvoke(messages: list, config: dict) -> Split:
        sent.append(messages)
        return Split(blocks=next(answers))

    model = SimpleNamespace(ainvoke=ainvoke)
    shaped = SimpleNamespace(with_structured_output=lambda *_, **__: model)
    monkeypatch.setattr(statements, "chat_model", lambda *_, **__: shaped)
    chunk = {"id": "a", "seq": 0, "text": "<p>Report it.</p><p>Keep it. Sign it.</p>"}
    await statements.split([chunk], [], UsageTracker(), AsyncMock())
    found = [s["text"] for s in json.loads(chunk["statements"])]
    assert found == ["Report it.", "Keep it.", "Sign it."]
    # The repair is asked for the parts its faults name, and block 0 stands as first given.
    assert "Give only the parts these faults name" in sent[1][-1][1]
    assert "Block 1: word 0 is 'Keep', not 'Sign'" in sent[1][-1][1]
