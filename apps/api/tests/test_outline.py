import io
import json

from pypdf import PdfWriter

from knowledge_assistant.clients.mock_llm import OCR
from knowledge_assistant.indexing.outline import (
    LINE_CHARS,
    ROW,
    ROW_CHARS,
    Heading,
    Outline,
    Span,
    bookmarks,
    lines,
    mark,
    outline,
    request,
)
from knowledge_assistant.indexing.structure import blocks, document_passages, sections
from knowledge_assistant.usage.tracker import UsageTracker

CONTENTS = [
    "Guide title\n\n# Contents\n\n| Part | Page |\n|---|---:|\n| Rules | 2 |",
    "# Rules\n\nStaff must sign in.",
]


def pdf_with_bookmarks() -> bytes:
    writer = PdfWriter()
    for _ in range(3):
        writer.add_blank_page(width=200, height=200)
    part = writer.add_outline_item("Part one", 0)
    writer.add_outline_item("Detail", 2, parent=part)
    writer.add_outline_item("Part two", 1)
    writer.add_outline_item("Nowhere", None)
    buffer = io.BytesIO()
    writer.write(buffer)
    return buffer.getvalue()


def test_the_model_reads_text_lines_with_their_page_and_table_rows_marked() -> None:
    texts = [f"# Guide\n\n| Item | Rule |\n|---|---|\n| A | {'x' * 200} |", f"Body {'y' * 200}"]
    shown = lines(texts)
    assert [(line.page, line.index, line.table) for line in shown] == [
        (1, 0, False),
        (1, 2, True),
        (1, 4, True),
        (2, 0, False),
    ]
    assert shown[1].text == f"{ROW}| Item | Rule |" and len(shown[2].text) == len(ROW) + ROW_CHARS
    assert len(shown[3].text) == LINE_CHARS
    sent = json.loads(request("guide.pdf", shown, []))
    assert sent["lines"].splitlines()[0] == "0|1|# Guide" and "declared_outline" not in sent


def test_only_the_outline_headings_are_marked_at_their_level() -> None:
    texts = [
        "# Department for Education\n\n**Support for pupils with**\npoor attendance\n\nBody one.",
        "## Not a heading\n\n**Monitoring**\n\nBody two.",
    ]
    shown = lines(texts)
    found = Outline(
        headings=[Heading(first=1, last=2, level=1), Heading(first=5, last=5, level=2)],
        contents=[],
    )
    marked, rejected = mark(texts, shown, found)
    heading = "Support for pupils with poor attendance"
    assert [s.path for s in sections(blocks(marked))] == [[], [heading], [heading, "Monitoring"]]
    assert marked[0].startswith("Department for Education\n") and "Not a heading" in marked[1]
    assert not rejected


def test_faulty_heading_spans_are_rejected_and_counted() -> None:
    texts = ["Intro.\n\n***\n\n| Name | Role |\n|---|---|\n| Ann | Lead |\n\nHeading one\n\nBody."]
    spans = [(0, 5, 1), (1, 1, 1), (2, 2, 1), (4, 4, 1), (4, 4, 2), (5, 9, 1), (5, 4, 1), (5, 5, 0)]
    found = Outline(
        headings=[Heading(first=a, last=b, level=level) for a, b, level in spans], contents=[]
    )
    marked, rejected = mark(texts, lines(texts), found)
    assert rejected == {
        "heading_shape": 3,
        "heading_in_table": 1,
        "heading_overlap": 1,
        "heading_ids": 2,
    }
    assert [(b.kind, b.text[:11]) for b in blocks(marked)] == [
        ("text", "Intro."),
        ("text", "***"),
        ("table", "| Name | Ro"),
        ("heading", "Heading one"),
        ("text", "Body."),
    ]


def test_a_table_of_contents_is_left_out_with_its_dividers() -> None:
    found = Outline(headings=[Heading(first=4, last=4, level=1)], contents=[Span(first=1, last=3)])
    marked, rejected = mark(CONTENTS, lines(CONTENTS), found)
    _, passages = document_passages(marked)
    assert [(p["path"], p["text"]) for p in passages] == [
        ([], "Guide title"),
        (["Rules"], "Staff must sign in."),
    ]
    assert not rejected


def test_contents_that_hold_a_heading_or_end_the_document_stay() -> None:
    spans = [Span(first=1, last=5), Span(first=5, last=5), Span(first=3, last=9)]
    found = Outline(headings=[Heading(first=4, last=4, level=1)], contents=spans)
    marked, rejected = mark(CONTENTS, lines(CONTENTS), found)
    assert rejected == {"contents_holds_heading": 1, "contents_last": 1, "contents_ids": 1}
    assert marked == [
        "Guide title\n\nContents\n\n| Part | Page |\n|---|---:|\n| Rules | 2 |",
        CONTENTS[1],
    ]


def test_bookmarks_give_title_page_and_depth() -> None:
    assert bookmarks(pdf_with_bookmarks()) == [
        {"title": "Part one", "page": 1, "depth": 1},
        {"title": "Detail", "page": 3, "depth": 2},
        {"title": "Part two", "page": 2, "depth": 1},
        {"title": "Nowhere", "page": None, "depth": 1},
    ]
    assert bookmarks(b"%PDF-1.7 broken") == []


async def test_the_outline_call_marks_the_headings_it_returns() -> None:
    tracker = UsageTracker()
    assert await outline("claims.pdf", [OCR], pdf_with_bookmarks(), tracker) == ([OCR], {})
    spent = tracker.input_tokens
    assert spent > 0
    assert await outline("blank.pdf", ["", "  "], b"", tracker) == (["", "  "], {})
    assert tracker.input_tokens == spent
