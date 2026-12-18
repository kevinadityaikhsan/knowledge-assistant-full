"""A passage's blocks, the check on the model's statements, and the split stage around them."""

import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from knowledge_assistant.indexing import statements
from knowledge_assistant.indexing.statements import Block, Split, Statement, aligned, blocks
from knowledge_assistant.usage.tracker import UsageTracker


def test_markdown_structure_decides_the_blocks_and_a_soft_break_stays_inside_one() -> None:
    text = (
        "# Leave\n\nStaff get 25 days\nof leave.\n\n- Ask HR\n3. Sign it\n\n"
        "> A quote.\n>\n> Jane Doe, Chair\n\n| Role | Days |\n|---|---|\n| Intern | 12 |\n\n"
        "```text\nStart\n└── End\n```"
    )
    assert [(b["kind"], b["label"], b["text"]) for b in blocks(text)] == [
        ("heading", "", "Leave"),
        ("paragraph", "", "Staff get 25 days\nof leave."),
        ("item", "-", "Ask HR"),
        ("item", "3.", "Sign it"),
        ("quote", "", "A quote."),
        ("quote", "", "Jane Doe, Chair"),
        ("row", "", "| Role | Days |"),
        ("row", "", "| Intern | 12 |"),
        ("line", "", "Start"),
        ("line", "", "└── End"),
    ]


def test_raw_html_keeps_its_lines_as_statements() -> None:
    found = blocks("<div>Held text.</div>\n\nNext.")
    assert [(b["kind"], b["text"]) for b in found] == [
        ("line", "<div>Held text.</div>"),
        ("paragraph", "Next."),
    ]


def _said(*parts: tuple[str | None, str]) -> list[Statement]:
    return [Statement(label=label, text=text) for label, text in parts]


def test_statements_are_cut_from_the_block_itself() -> None:
    block = "Report it at once.  \n■ Keep a record."
    said = _said((None, "Report it at once."), ("■", "Keep a record."))
    assert aligned(block, said) == [("", "Report it at once."), ("■", "Keep a record.")]


def test_markup_the_model_moves_or_drops_does_not_fail_the_check() -> None:
    bold = "**B. Informasi kecelakaan**  \n(Kejadian Kebakaran)"
    said = _said(("B.", "**Informasi kecelakaan**"), (None, "(Kejadian Kebakaran)"))
    assert aligned(bold, said) == [("B.", "Informasi kecelakaan"), ("", "(Kejadian Kebakaran)")]
    notes = "<sup>11</sup> See the plans.  \n<sup>12</sup> https://example.org/a"
    said = _said(("11", "See the plans."), ("12", "https://example.org/a"))
    assert aligned(notes, said) == [("11", "See the plans."), ("12", "https://example.org/a")]


def test_markup_the_block_holds_unseen_may_be_copied_or_left_out() -> None:
    block = "See [the guide](https://x.org/a) &amp; more. Then sign."
    copied = _said((None, "See [the guide](https://x.org/a) &amp; more."), (None, "Then sign."))
    shown = _said((None, "See the guide & more."), (None, "Then sign."))
    expected = [("", "See [the guide](https://x.org/a) &amp; more."), ("", "Then sign.")]
    assert aligned(block, copied) == expected
    assert aligned(block, shown) == expected


def test_a_statement_keeps_the_emphasis_that_wraps_it_whole() -> None:
    block = "**£24.6 billion**  \nAnnual costs in **2024/25**."
    said = _said((None, "£24.6 billion"), (None, "Annual costs in 2024/25."))
    assert aligned(block, said) == [("", "**£24.6 billion**"), ("", "Annual costs in **2024/25**.")]
    note = _said((None, "Estimates from the cost model."))
    assert aligned("*Estimates from the cost model.*", note) == [
        ("", "*Estimates from the cost model.*")
    ]


def test_a_label_also_left_in_the_text_is_read_once() -> None:
    said = _said(("11", "<sup>11</sup> See the plans."))
    assert aligned("<sup>11</sup> See the plans.", said) == [("11", "See the plans.")]


def test_a_blank_of_underscores_is_text_and_not_emphasis() -> None:
    block = "Nama : a. ______ Umur : ____ tahun"
    said = _said((None, "Nama : a. ______"), (None, "Umur : ____ tahun"))
    assert aligned(block, said) == [("", "Nama : a. ______"), ("", "Umur : ____ tahun")]


def test_a_comparison_sign_is_text_and_not_a_tag() -> None:
    said = _said((None, "Scores < 5 or > 9 fail."), (None, "Others pass."))
    assert aligned("Scores < 5 or > 9 fail. Others pass.", said) == [
        ("", "Scores < 5 or > 9 fail."),
        ("", "Others pass."),
    ]


def test_changed_or_missing_words_fail_the_check() -> None:
    assert aligned("Report it at once.", _said((None, "Report it now."))) is None
    assert aligned("Report it. Keep it.", _said((None, "Report it."))) is None
    assert aligned("Report it.", _said(("1.", "Report it."))) is None


def _model(*answers: dict[int, list[tuple[str | None, str]]]):
    """A split model giving these answers in turn, each block id with its statements."""
    asked: list[list[int]] = []
    replies = iter(answers)

    async def ainvoke(messages: list, config: dict) -> Split:
        asked.append([b["id"] for b in json.loads(messages[1][1])["blocks"]])
        reply = next(replies)
        return Split(blocks=[Block(id=n, statements=_said(*parts)) for n, parts in reply.items()])

    model = SimpleNamespace(ainvoke=ainvoke)
    return SimpleNamespace(with_structured_output=lambda *_, **__: model), asked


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


async def test_a_passage_is_split_once_and_held_on_its_chunk(monkeypatch, kept) -> None:
    chunk = {
        "id": "a",
        "seq": 0,
        "text": "## Leave\n\n1. Staff rest. Managers sign.\n\n| A | B |\n|---|---|",
    }
    reply = {0: [(None, "Leave")], 1: [(None, "Staff rest."), (None, "Managers sign.")]}
    asked = await _split(monkeypatch, [chunk], [], reply)
    assert asked == [[0, 1]]
    assert [(s["kind"], s["label"], s["text"]) for s in json.loads(chunk["statements"])] == [
        ("heading", "", "Leave"),
        ("item", "1.", "Staff rest."),
        ("item", "", "Managers sign."),
        ("row", "", "| A | B |"),
    ]
    kept.assert_awaited_once_with(chunk)
    # The same request on a retry is answered by what the chunk holds.
    assert await _split(monkeypatch, [chunk], []) == []


async def test_a_block_failing_the_check_is_asked_again_alone(monkeypatch, kept) -> None:
    chunk = {"id": "a", "seq": 0, "text": "Report it.\n\nKeep it."}
    wrong, right = {0: [(None, "Report it.")], 1: [(None, "Keep this.")]}, {1: [(None, "Keep it.")]}
    assert await _split(monkeypatch, [chunk], [], wrong, right) == [[0, 1], [1]]
    assert [s["text"] for s in json.loads(chunk["statements"])] == ["Report it.", "Keep it."]


async def test_a_block_failing_twice_stays_whole_and_is_logged(monkeypatch, kept, caplog) -> None:
    chunk = {"id": "a", "seq": 4, "text": "Keep it. Sign it.\n\nReport it."}
    wrong = {0: [(None, "Keep this."), (None, "Sign it.")], 1: [(None, "Report it.")]}
    await _split(monkeypatch, [chunk], [], wrong, {0: [(None, "Keep it")]})
    found = [s["text"] for s in json.loads(chunk["statements"])]
    assert found == ["Keep it. Sign it.", "Report it."]
    assert "Passage 4" in caplog.text and "Keep it. Sign it." in caplog.text


async def test_a_block_the_compared_edition_holds_keeps_its_statements(monkeypatch, kept) -> None:
    old = {"text": "Report it. Keep it.\n\nOld rule."}
    old["statements"] = json.dumps(
        [
            {"kind": "paragraph", "label": "", "text": "Report it.", "block": 0},
            {"kind": "paragraph", "label": "", "text": "Keep it.", "block": 0},
            {"kind": "paragraph", "label": "", "text": "Old rule.", "block": 1},
        ]
    )
    chunk = {"id": "a", "seq": 0, "text": "New rule.\n\nReport it. Keep it."}
    asked = await _split(monkeypatch, [chunk], [old], {0: [(None, "New rule.")]})
    assert asked == [[0]]
    found = [(s["text"], s["block"]) for s in json.loads(chunk["statements"])]
    assert found == [("New rule.", 0), ("Report it.", 1), ("Keep it.", 1)]


async def test_a_rewrapped_or_renumbered_block_keeps_the_earlier_division(
    monkeypatch, kept
) -> None:
    old = {"text": "3. Report it.\n   Keep it."}
    old["statements"] = json.dumps(
        [
            {"kind": "item", "label": "3.", "text": "Report it.", "block": 0},
            {"kind": "item", "label": "", "text": "Keep it.", "block": 0},
        ]
    )
    chunk = {"id": "a", "seq": 0, "text": "4. Report **it**. Keep it."}
    assert await _split(monkeypatch, [chunk], [old]) == []
    found = [(s["label"], s["text"]) for s in json.loads(chunk["statements"])]
    assert found == [("4.", "Report **it**."), ("", "Keep it.")]


async def test_a_worksheet_passage_takes_its_lines_as_statements(monkeypatch, kept) -> None:
    text = "# Contents\n| Injury claims |\n| 1 | Claims by region |\nNote: (1) Provisional."
    chunk = {"id": "a", "seq": 0, "kind": "text", "worksheet": "Contents", "text": text}
    assert await _split(monkeypatch, [chunk], []) == []
    assert [(s["kind"], s["text"]) for s in json.loads(chunk["statements"])] == [
        ("heading", "Contents"),
        ("paragraph", "| Injury claims |"),
        ("paragraph", "| 1 | Claims by region |"),
        ("paragraph", "Note: (1) Provisional."),
    ]


async def test_worksheet_rows_are_not_split(monkeypatch, kept) -> None:
    chunk = {"id": "a", "seq": 0, "kind": "rows", "text": "A2=Taxi"}
    assert await _split(monkeypatch, [chunk], []) == []
    assert "statements" not in chunk


def test_a_chunk_without_statements_fails_loudly() -> None:
    with pytest.raises(ValueError, match="Passage 3 holds no statements"):
        statements.stored({"seq": 3, "text": "Report it."})


def test_a_block_two_earlier_passages_hold_keeps_one_set_of_statements() -> None:
    held = json.dumps([{"kind": "paragraph", "label": "", "text": "Sign in.", "block": 0}])
    chunks = [{"text": "Sign in.", "statements": held}, {"text": "Sign in.", "statements": held}]
    assert statements.earlier_blocks(chunks)["Signin."] == _said((None, "Sign in."))
