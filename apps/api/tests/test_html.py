"""Checks that a reader sees each sign a page prints, and only the marks of HTML are left out."""

import html
import re

import pytest

from knowledge_assistant.shared.html import (
    AROUND,
    INLINE,
    blocks,
    cited,
    outside,
    printed,
    quoted,
    seen,
    standard,
)
from knowledge_assistant.shared.text import squash

PRINTED = [
    ">5 mg per day: refer",
    "ALT <ULN and bilirubin >2 mg/dL",
    "Range <LLN> to <ULN>.",
    "|Z| < 2 is normal.",
    "Give 2*500 mg or 4*250 mg.",
    "=B2*C2*D2 and Premium = salary*rate*months",
    "Ada / Tidak *)",
    "Name:______ Date:______",
    "Run __init__.py at C:\\>",
    "See 5[2](a) and form_a_2.",
    "# of patients",
    "Q&A; R&D",
    "- 5 °C",
]


@pytest.mark.parametrize("text", PRINTED)
def test_a_printed_sign_is_seen_as_printed(text: str) -> None:
    written = html.escape(text, quote=False)
    assert printed(written) == seen(f"<p>{written}</p>") == text
    # A model writes a sign as it pleases, and the HTML standard's parse reads it as printed.
    if not re.search(r"<[A-Za-z]", text):
        assert printed(str(standard(text)[0])) == text


@pytest.mark.parametrize(
    ("written", "shown"),
    [
        ("<h2>Do <b>not</b> enter</h2>", "Do not enter"),
        (
            "<p>150 x 10<sup>9</sup>/L of CO<sub>2</sub> and K<sup>+</sup></p>",
            "150 x 10⁹/L of CO₂ and K⁺",
        ),
        ("<p>Dose<sup>a</sup> of 5 mg on the 5<sup>th</sup></p>", "Dose a of 5 mg on the 5 th"),
        ("<p>C<sub>max</sub> rises</p>", "Cmax rises"),
        ("<p>Refer if:<br>&gt;5 mg per day</p>", "Refer if:\n>5 mg per day"),
    ],
)
def test_the_marks_of_html_are_left_out_and_raised_digits_stay_raised(
    written: str, shown: str
) -> None:
    assert seen(written) == shown
    assert printed(written) == " ".join(shown.split())


TABLE = (
    "<section><h2>Fire</h2><table><caption>Table 3: Hazards</caption>"
    "<thead><tr><th>Hazard</th><th>Control</th></tr></thead>"
    "<tbody><tr><td>Fire<br>• Paper</td><td><ul><li>Exits</li><li>Alarms</li></ul></td></tr>"
    "</tbody></table><ul><li>1. Check daily</li></ul></section>"
)


def test_each_block_is_a_line_and_a_rows_cells_stand_apart() -> None:
    assert seen(TABLE) == (
        "Fire\nTable 3: Hazards\nHazard\tControl\nFire • Paper\tExits Alarms\n1. Check daily"
    )


def test_a_passage_is_read_in_blocks_a_row_whole_with_what_its_cells_hold() -> None:
    found = [(kind, printed(str(tag))) for kind, tag in blocks(TABLE)]
    assert found == [
        ("heading", "Fire"),
        ("heading", "Table 3: Hazards"),
        ("row", "Hazard Control"),
        ("row", "Fire • Paper Exits Alarms"),
        ("item", "1. Check daily"),
    ]


def test_a_copy_cut_inside_elements_reads_their_tags_as_marks() -> None:
    copy = "provision is:</p>\n<ul>\n<li>a stocked first-aid kit (see Q4);"
    assert printed(copy) == "provision is: a stocked first-aid kit (see Q4);"
    assert squash(copy) in squash(f"<p>The minimum {copy}</li></ul>")


def test_an_item_holding_a_list_is_a_block_of_its_own_words() -> None:
    items = "<ul><li>Public administration<ul><li>Ill health: higher</li></ul></li></ul>"
    found = [(kind, printed(str(tag))) for kind, tag in blocks(items)]
    assert found == [("item", "Public administration"), ("item", "Ill health: higher")]


def test_a_quote_is_found_again_with_or_without_the_marks_it_copies() -> None:
    whole = squash(TABLE)
    copies = [str(tag) for _, tag in blocks(TABLE)] + [
        tag.decode_contents() for _, tag in blocks(TABLE)
    ]
    words = seen(TABLE).split()
    spans = [" ".join(words[a:b]) for a in range(len(words)) for b in range(a + 1, len(words) + 1)]
    assert [quote for quote in copies + spans if squash(quote) not in whole] == []


def test_each_statement_and_cell_a_model_may_cite_carries_an_id_and_keeps_every_word() -> None:
    passage = (
        "<h2>Doses</h2><p>Give it with food. Take it at night.</p>"
        "<ul><li>a written policy<ul><li>Twice a day</li></ul></li></ul>"
        "<table><tr><th>Drug</th><th>Dose</th></tr>"
        "<tr><td>Linezolid</td><td>600 mg</td></tr></table>"
    )
    statements = [
        {"block": 0, "label": "", "text": "Doses"},
        {"block": 1, "label": "", "text": "Give it with food."},
        {"block": 1, "label": "", "text": "Take it at night."},
        # A word the split takes for a label is still shown with its statement.
        {"block": 2, "label": "a", "text": "written policy"},
        {"block": 3, "label": "", "text": "Twice a day"},
    ]
    marked, texts, places, _ = cited(passage, statements)
    assert seen(marked).split() == seen(passage).split()
    assert texts == {
        "s1": "Doses",
        "s2": "Give it with food.",
        "s3": "Take it at night.",
        "s4": "a written policy",
        "s5": "Twice a day",
        "c1": "Drug",
        "c2": "Dose",
        "c3": "Linezolid",
        "c4": "600 mg",
    }
    where = {"s1": 0, "s2": 1, "s3": 1, "s4": 2, "s5": 3, "c1": 4, "c2": 4, "c3": 5, "c4": 5}
    assert places == where
    assert '<span id="s3">Take it at night.</span>' in marked and 'id="c4"' in marked


def test_a_cell_that_says_several_things_is_cited_by_each_of_its_statements() -> None:
    passage = (
        "<table><tr><th>Hazard</th><th>Controls</th></tr>"
        "<tr><td>Electrical</td><td>• Lamps are 24 V.<br/>• Tools are tested annually.</td></tr>"
        "</table>"
    )
    parts = {"1": [["•", "Lamps are 24 V.", False], ["•", "Tools are tested annually.", False]]}
    statements = [
        {"block": 0, "label": "", "text": "<tr><th>Hazard</th><th>Controls</th></tr>"},
        {"block": 1, "label": "", "text": "<tr>…</tr>", "parts": parts},
    ]
    marked, texts, places, _ = cited(passage, statements)
    assert seen(marked).split() == seen(passage).split()
    assert texts == {
        "c1": "Hazard",
        "c2": "Controls",
        "c3": "Electrical",
        "s1": "• Lamps are 24 V.",
        "s2": "• Tools are tested annually.",
    }
    assert places == {"c1": 0, "c2": 0, "c3": 1, "s1": 1, "s2": 1}
    assert '<td>• <span id="s1">Lamps are 24 V.</span> • <span id="s2">' in marked


def test_a_quote_carries_the_words_around_it_so_a_repeated_one_is_marked_where_it_stands() -> None:
    texts = ["Low hazard", "Fewer than 25", "At least one appointed person", "Higher hazard"]
    assert quoted(texts, [2]) == [
        {
            "text": "At least one appointed person",
            "before": "Low hazard Fewer than 25"[-AROUND:],
            "after": "Higher hazard",
        }
    ]


def test_a_page_break_between_two_words_reads_as_the_space_it_stands_for() -> None:
    from knowledge_assistant.shared.html import PAGE_BREAK, printed, seen, unbroken

    cell = f"<table><tr><td>provision and use of{PAGE_BREAK}goggles</td></tr></table>"
    assert printed(cell) == seen(cell) == "provision and use of goggles"
    assert "of goggles" in unbroken(cell)
    # A join that wrote its own space keeps one.
    assert printed(f"<p>of {PAGE_BREAK}goggles</p>") == "of goggles"


@pytest.mark.parametrize(
    ("written", "read", "faults"),
    [
        ("R&D and Q&A; at <5 mg", "R&amp;D and Q&amp;A; at &lt;5 mg", []),
        ("<li>One<li>Two", "<li>One</li><li>Two</li>", []),
        ("<title>Report</title>Page 3", "<title>Report</title>Page 3", []),
        ('<html><body class="page">Page 3</body></html>', "Page 3", []),
        ("Claims <SUB and above are paid", "Claims ", ["text ending inside a tag"]),
    ],
    ids=[
        "signs",
        "end tags left out",
        "a head's element",
        "a document's wrappers",
        "an unescaped sign",
    ],
)
def test_a_models_html_is_read_as_the_html_standard_parses_it(
    written: str, read: str, faults: list[str]
) -> None:
    soup, found = standard(written)
    assert (str(soup), found) == (read, faults)


def test_what_a_piece_holds_beyond_the_allowed_markup_is_named() -> None:
    soup, _ = standard('<b>Keep</b> <u>out</u> <sub and="">2</sub><!-- note -->')
    assert outside(soup, INLINE) == ["`and` on `sub`", "`u`", "a comment"]


@pytest.mark.parametrize("dash", ["-", "‐", "–", "—", "―", "⸺", "−"])
def test_every_dash_unicode_defines_and_the_minus_sign_compare_as_a_hyphen(dash: str) -> None:
    assert squash(f"<p>5{dash}10 mg</p>") == "5-10 mg"


def test_a_newline_in_a_blocks_text_is_a_space_and_only_a_line_break_parts_its_lines() -> None:
    assert (
        seen("<p>Wash the cut\nwith water<br>Cover it</p>") == "Wash the cut with water\nCover it"
    )


def test_a_page_break_parts_a_passages_words_by_the_page_each_stands_on() -> None:
    from knowledge_assistant.shared.html import PAGE_BREAK, page_parts

    cell = f"<td>through {PAGE_BREAK}the <b>roof</b> of CO<sub>2</sub></td>"
    row = f"<tr><td>Fit guards</td>{cell}</tr>"
    assert page_parts(row, 3) == [
        {"text": "Fit guards through", "page": 3},
        {"text": "the roof of CO₂", "page": 4},
    ]
