"""The model's reading of a page made the HTML record the knowledge base stores, or refused."""

import pytest
from bs4 import BeautifulSoup

from knowledge_assistant.clients.llm import Refused
from knowledge_assistant.indexing.ocr import OCR_PROMPT
from knowledge_assistant.indexing.page_record import (
    ATTRIBUTES,
    ELEMENTS,
    GRID,
    Page,
    document_record,
    record,
)
from knowledge_assistant.shared.table_grid import headers, laid_out

READ = "<table><tr><th>Dose</th><th>Age</th></tr><tr><td>5 mg</td><td>Adult</td></tr></table>"
RECORDED = (
    "<table><tbody><tr><th>Dose</th><th>Age</th></tr><tr><td>5 mg</td><td>Adult</td></tr>"
    "</tbody></table>"
)


def test_the_prompt_names_every_element_and_attribute_the_record_keeps() -> None:
    for name in (*ELEMENTS, *ATTRIBUTES):
        assert f"`{name}`" in OCR_PROMPT


@pytest.mark.parametrize(
    ("reading", "fault"),
    [
        ("```html\n<p>Take 5 mg</p>\n```", "code fence"),
        ('<div class="x"><p>Rate <span>A</span></p></div>', "`div`"),
        ('<p align="center">Rate</p>', "`align` on `p`"),
        ("<p><strong>Keep out</strong> <em>now</em></p>", "`strong`"),
        ('<p>See <a href="https://example.org/x">the figures</a>.</p>', "`a`"),
        ("<table><tr><td>Order boots.<hr>Brief staff.</td></tr></table>", "`hr`"),
        ("<p>ALT <ULN and AST >3</p>", "`uln`"),
        ("<p>Claims <SUB and above are paid", "text ending inside a tag"),
        ("<title>Annual report</title><p>Page 3</p>", "`title`"),
        ("<p>Page 3<!-- the footer --></p>", "a comment"),
        ("<table><thead><tr><td>(3)</td></tr></thead></table>", "a `td` that prints text"),
        ('<table><tr><th scope="colgroup">2025</th></tr></table>', '`scope="colgroup"`'),
        ('<table><tr><td colspan="2x">5</td></tr></table>', '`colspan="2x"`'),
        ('<table><tr><td colspan="0">5</td></tr></table>', '`colspan="0"`'),
    ],
    ids=[
        "code fence",
        "presentational elements",
        "presentational attributes",
        "other names for bold and italic",
        "a link",
        "a rule",
        "an unescaped sign that reads as a tag",
        "an unescaped sign the text ends in",
        "an element of a document's head",
        "a comment",
        "a title written as data in the head",
        "a column group scope with no column group",
        "a span that is no number",
        "a span of no columns",
    ],
)
def test_a_reading_that_holds_more_than_a_record_is_refused_with_its_fault(
    reading: str, fault: str
) -> None:
    with pytest.raises(Refused, match=None) as refused:
        record(reading)
    assert fault in str(refused.value)


@pytest.mark.parametrize(
    ("reading", "kept"),
    [
        ("Take 5 mg<sup>a</sup> daily<p>Next</p>", "<p>Take 5 mg<sup>a</sup> daily</p><p>Next</p>"),
        ("<p>bicarbonate <15 mmol and R&D</p>", "<p>bicarbonate &lt;15 mmol and R&amp;D</p>"),
        ("<ul><li>One<li>Two</ul>", "<ul><li>One</li><li>Two</li></ul>"),
        ("<p>First<p>Second", "<p>First</p><p>Second</p>"),
        ("<p>See<figure><figcaption>Figure 2</figcaption></figure>", "<p>See</p><figure>"),
        ("<table><tr><td>Fire<td>Smoke</table>", "<td>Fire</td><td>Smoke</td>"),
        (READ, RECORDED),
        ('<html><body class="page"><p>Page 3</p></body></html>', "<p>Page 3</p>"),
        ('<table><tr><th scope="Row">A</th><td>1</td></tr></table>', '<th scope="Row">A</th>'),
    ],
    ids=[
        "loose text",
        "printed signs",
        "items without end tags",
        "paragraphs without end tags",
        "a block that ends a paragraph",
        "cells without end tags",
        "a table's implied row group",
        "a document's wrappers",
        "a keyword in capitals",
    ],
)
def test_the_record_holds_the_reading_as_the_html_standard_parses_it(
    reading: str, kept: str
) -> None:
    assert kept in record(reading)


def test_the_parts_a_page_sets_apart_keep_their_elements() -> None:
    reading = (
        "<header><p>Annual report</p></header><section><h2>Box 1</h2><p>Note</p></section>"
        "<figure><figcaption>Figure 2</figcaption><ul><li>A → B</li></ul></figure>"
        "<footer><p>Page 3</p></footer>"
    )
    assert record(reading) == reading


def test_text_a_part_of_the_page_holds_outside_its_blocks_is_a_paragraph() -> None:
    reading = (
        "<header>Health and Safety Executive</header>"
        "<footer><b>UKD</b>/EC 04/2018<p>Page 3</p></footer>"
    )
    assert record(reading) == (
        "<header><p>Health and Safety Executive</p></header>"
        "<footer><p><b>UKD</b>/EC 04/2018</p><p>Page 3</p></footer>"
    )


@pytest.mark.parametrize(
    ("cell", "columns"), [('scope="col"', 2), ('scope="rowgroup"', 2), ('colspan="2"', 3)]
)
def test_a_cell_keeps_the_attributes_that_state_its_place(cell: str, columns: int) -> None:
    values = f"<tr>{'<td>5</td>' * columns}</tr>"
    held = record(f"<table><tr><th {cell}>Dose</th><th>Age</th></tr>{values}</table>")
    assert f"<th {cell}>Dose</th>" in held


def test_a_title_in_a_tables_head_titles_the_values_below_it() -> None:
    head = "<thead><tr><th>Stage 1</th></tr><tr><th>(3)</th></tr></thead>"
    held = record(f"<table>{head}<tbody><tr><td>5</td></tr></tbody></table>")
    cells = laid_out(BeautifulSoup(held, "html.parser").table)
    assert [h.text for h in headers(cells)[-1]] == ["(3)", "Stage 1"]


def test_an_empty_place_in_a_tables_head_is_an_empty_cell() -> None:
    head = "<thead><tr><td></td><th>2025</th></tr></thead>"
    assert "<td></td>" in record(
        f"<table>{head}<tbody><tr><th>A</th><td>1</td></tr></tbody></table>"
    )


@pytest.mark.parametrize(
    "table",
    [
        "<table><tr><th>Dose</th><th>Age</th></tr><tr><td>5</td><td>Adult</td><td>x</td></tr></table>",
        (
            '<table><tr><th rowspan="2">No.</th><th>Item</th></tr><tr><td>(1)</td><td>(2)</td></tr>'
            "</table>"
        ),
        (
            '<table><tr><td>A</td><td rowspan="2">B</td><td>C</td></tr>'
            '<tr><td colspan="2">D</td><td>E</td></tr></table>'
        ),
        '<table><tr><td rowspan="3">A</td><td>B</td></tr></table>',
        "<table><tr></tr><tr><td>A</td></tr></table>",
        "<table><tr><td>A <table><tr><td>5 mg</td></tr></table></td></tr></table>",
    ],
    ids=[
        "a row past the others",
        "a span over a printed cell",
        "cells that overlap",
        "a span past the table's rows",
        "a row with no cell",
        "a table in a table",
    ],
)
def test_a_table_whose_cells_dont_make_one_grid_is_refused(table: str) -> None:
    with pytest.raises(Refused, match=GRID):
        record(table)


def test_a_documents_file_holds_each_page_in_a_section_naming_its_number_and_answers() -> None:
    held = document_record([Page("<p>One</p>", ["a"]), Page("<p>Two</p>", ["b", "c"])])
    assert held == (
        '<section data-page="1" data-answers="a">\n<p>One</p>\n</section>\n'
        '<section data-page="2" data-answers="b c">\n<p>Two</p>\n</section>\n'
    )


@pytest.mark.parametrize(
    "reading",
    [
        READ,
        "<ul><li>One<li>Two</ul><p>R&D at <15 mg<sup>2</sup>",
        "<header>Report</header><section><h2>Box</h2>Loose text<br>next line</section>",
        (
            '<table><thead><tr><td></td><th scope="col">2025</th></tr></thead>'
            '<tbody><tr><th scope="row">A</th><td>1</td></tr></tbody></table>'
        ),
    ],
)
def test_a_record_is_read_back_as_itself_by_the_entrance_and_by_every_reader(reading: str) -> None:
    held = record(reading)
    # Readers parse stored records with the standard library, the entrance with Lexbor.
    assert record(held) == held == str(BeautifulSoup(held, "html.parser"))
