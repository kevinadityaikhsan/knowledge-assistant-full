from pathlib import Path

import pytest
from held import with_statements
from openpyxl.utils.cell import get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet, read
from knowledge_assistant.indexing.changes import differing, sentences
from knowledge_assistant.indexing.chunking import CHUNK_SIZE, chunk_pages, chunk_sheets
from knowledge_assistant.indexing.page_record import record
from knowledge_assistant.shared.html import seen
from knowledge_assistant.tables.index import slices

WORKBOOKS = sorted((Path(__file__).parents[3] / "evaluation/documents").rglob("*.xlsx"))


def test_short_document_is_one_chunk_on_its_page() -> None:
    page = "<h1>Policy</h1>\n<p>Claims are submitted within 30 days.</p>"
    assert chunk_pages([page], {}) == [
        {
            "text": page,
            "seen": "Policy\nClaims are submitted within 30 days.",
            "page_start": 1,
            "page_end": 1,
            "section": "Policy",
            "unconfirmed": [],
            "carried": [],
        }
    ]


def test_a_passage_keeps_where_its_unconfirmed_blocks_stand_without_their_mark() -> None:
    page = '<h1>Doses</h1><p>Give 5 mg.</p><p data-unconfirmed="">Give 40 mg daily.</p>'
    [chunk] = chunk_pages([page], {})
    assert chunk["unconfirmed"] == [2] and "data-unconfirmed" not in chunk["text"]


def _page(name: str) -> str:
    paragraph = (f"{name} paragraph sentence. " * 15).strip()
    return "\n".join([f"<p>{paragraph}</p>"] * 30)


def _table(rows: list[str], head: str = "", caption: str = "") -> str:
    caption = f"<caption>{caption}</caption>" if caption else ""
    head = f"<thead><tr>{head}</tr></thead>" if head else ""
    return (
        f"<table>{caption}{head}<tbody>{''.join(f'<tr>{row}</tr>' for row in rows)}</tbody></table>"
    )


def test_short_pages_stay_separate_chunks() -> None:
    chunks = chunk_pages(
        ["<h1>Leave</h1><p>Annual leave is 12 days.</p>", "<p>Sick leave needs a note.</p>"], {}
    )

    assert [(c["page_start"], c["page_end"]) for c in chunks] == [(1, 1), (2, 2)]


def test_rows_that_one_cell_spans_stay_in_one_chunk() -> None:
    hazard = "Display screen equipment strains staff at a badly set workstation. " * 25
    rows = [f'<td rowspan="6">{hazard}</td><td>Action 0</td>'] + [
        f"<td>Action {n}</td>" for n in range(1, 6)
    ]
    page = _table(
        [f"{row}<td>{'Check the chair. ' * 60}</td>" for row in rows],
        "<th>Hazard</th><th>Action</th><th>Note</th>",
    )

    assert [c["text"] for c in chunk_pages([page], {})] == [page]


def test_long_pages_split_without_losing_or_repeating_text() -> None:
    pages = [_page("One"), _page("Two"), _page("Three")]
    chunks = chunk_pages(pages, {})

    assert all(c["page_start"] == c["page_end"] for c in chunks)
    assert [c["page_start"] for c in chunks] == sorted(c["page_start"] for c in chunks)
    assert len([c for c in chunks if c["page_start"] == 1]) > 1
    assert all(len(c["seen"]) <= CHUNK_SIZE for c in chunks)
    assert [w for c in chunks for w in c["seen"].split()] == [
        w for p in pages for w in seen(p).split()
    ]


def test_section_is_the_nearest_heading_above_even_on_an_earlier_page() -> None:
    pages = [
        "<h1>Travel</h1>" + "<p>Flights are booked by HR.</p>" * 300,
        "<p>Hotels are booked by Finance.</p>" * 20,
        "<h2>Hotels</h2>" + "<p>Hotel caps apply per night.</p>" * 300,
    ]
    chunks = chunk_pages(pages, {})

    assert chunks[0]["section"] == "Travel"
    assert next(c for c in chunks if c["page_start"] == 2)["section"] == "Travel"
    assert chunks[-1]["section"] == "Hotels"


def test_a_long_tables_parts_each_hold_its_caption_and_head_and_every_row_once() -> None:
    head = "<th>Area</th><th>Primary overall absence, %</th><th>Secondary overall absence, %</th>"
    rows = [f"<td>Local authority {i:03d}</td><td>4.0</td><td>5.5</td>" for i in range(400)]
    page = "<h1>Table 9</h1>" + _table(rows, head, "Absence by area")
    chunks = chunk_pages(["<h1>Cover</h1>", page, "<h1>Notes</h1><p>Not a table.</p>"], {})
    tables = [chunk for chunk in chunks if "Local authority" in chunk["text"]]
    assert len(tables) > 1
    assert all(
        f"<thead><tr>{head}</tr></thead>" in c["text"] and "Absence by area" in c["text"]
        for c in tables
    )
    assert all(chunk["section"] == "Table 9" for chunk in tables)
    assert all(chunk["page_start"] == chunk["page_end"] == 2 for chunk in tables)
    assert [row for chunk in tables for row in rows if row in chunk["text"]] == rows
    assert chunks[-1]["text"] == "<h1>Notes</h1><p>Not a table.</p>"


def test_a_tables_head_goes_with_its_own_parts_alone() -> None:
    first = _table(
        [f"<td>A{i}</td><td>{i}</td>" for i in range(1200)], "<th>Item</th><th>Number</th>"
    )
    second = _table(
        [f"<td>B{i}</td><td>{i}.0</td>" for i in range(1200)], "<th>Reason</th><th>Percentage</th>"
    )
    chunks = chunk_pages([first + second], {})
    continuation = next(c["text"] for c in chunks if "B1199" in c["text"])
    assert "<th>Reason</th>" in continuation and "<th>Item</th>" not in continuation


def test_a_part_that_starts_inside_a_group_of_rows_repeats_the_groups_title() -> None:
    rows = "".join(
        f"<tr><td>Dose {i}</td><td>{'Give with food. ' * 20}</td></tr>" for i in range(60)
    )
    group = '<tbody><tr><th scope="rowgroup" colspan="2">Ertapenem</th></tr>' + rows + "</tbody>"
    page = "<table><thead><tr><th>Use</th><th>Dose</th></tr></thead>" + group + "</table>"
    parts = [c["text"] for c in chunk_pages([page], {})]
    assert len(parts) > 1 and all("Ertapenem" in part for part in parts)


def test_a_title_row_that_also_holds_data_is_not_repeated_over_the_rows_of_another_part() -> None:
    first = (
        '<tr><th scope="rowgroup" rowspan="3">Fumes</th><td rowspan="3">Eyes</td><td>Vent</td></tr>'
    )
    long = "Keep the doors open. " * 30
    rest = "".join(f"<tr><td></td><td></td><td>{long}</td></tr>" for _ in range(40))
    page = (
        f"<table><tbody>{first}<tr><td>Mask</td></tr><tr><td>Test</td></tr>{rest}</tbody></table>"
    )
    parts = [c["text"] for c in chunk_pages([page], {})]
    assert len(parts) > 1 and all(record(part) == part for part in parts)


def test_every_passage_is_a_record_as_the_entrance_writes_it() -> None:
    head = '<th scope="col">Item</th><th scope="col">Number</th>'
    pages = [
        _page("One"),
        "<h1>Stock</h1>" + _table([f"<td>A{i}</td><td>{i}</td>" for i in range(900)], head),
    ]
    for chunk in chunk_pages(pages, {}):
        assert record(chunk["text"]) == chunk["text"]


def test_a_chunk_is_named_by_the_heading_over_most_of_its_text() -> None:
    pages = [
        "<h1>Training</h1><p>First-aiders refresh their training every year.</p>",
        (
            "<p>Safety Board</p><h2>Suggested numbers</h2>"
            "<p>One first-aider for 25 to 50 employees.</p>"
        ),
        "<h1>Safety Board</h1><h2>Further reading</h2><p>The guidance is available online.</p>",
    ]
    sections = [chunk["section"] for chunk in chunk_pages(pages, {})]
    assert sections == ["Training", "Suggested numbers", "Further reading"]


def _sheet(*rows: list[str], **options: object) -> Sheet:
    """A sheet of texts from A1, where an empty text leaves its cell out."""
    cells = [
        [Cell(f"{get_column_letter(c)}{r}", text, text) for c, text in enumerate(row, 1) if text]
        for r, row in enumerate(rows, 1)
    ]
    return Sheet("Notes", 1, [row for row in cells if row], **options)


def _chunks(sheet: Sheet) -> list[dict]:
    """The chunks of a worksheet without data tables, cut as indexing cuts it."""
    return chunk_sheets(slices([sheet], []))


@pytest.mark.parametrize("path", WORKBOOKS, ids=lambda path: path.stem[:40])
def test_a_worksheet_chunk_holds_the_rows_of_its_range_and_no_row_twice(path: Path) -> None:
    for sheet in read(path.read_bytes(), "xlsx"):
        chunks = _chunks(sheet)
        rows = {range_boundaries(row[0].coordinate)[1]: row for row in sheet.rows}
        held = []
        for chunk in chunks:
            _, top, _, bottom = range_boundaries(chunk["cell_range"])
            inside = [row for number, row in rows.items() if top <= number <= bottom]
            headers = {found.split(":")[0] for found in sheet.lists}
            lines = chunk["seen"].splitlines()[1:]
            repeated = len(lines) - len(inside)
            assert repeated == 0 or (repeated == 1 and headers and chunk is not chunks[0])
            for line, row in zip(lines[repeated:], inside, strict=True):
                assert all(" ".join(cell.text.split()) in line for cell in row)
            held += inside
        assert held == sheet.rows


def test_a_row_added_to_a_worksheet_is_the_only_one_its_new_version_shows_as_changed() -> None:
    rows = [[f"Note {n}", f"Figure {n} excludes railways."] for n in range(1, 30)]
    added = ["Note A", "Figures are provisional."]
    old, new = (sentences(with_statements(_chunks(_sheet(*f)))) for f in (rows, [added, *rows]))

    [(before, after)] = differing(old, new)
    assert before == [] and [s.text for s in after] == ["Note A Figures are provisional."]


def test_a_cell_writes_its_lines_apart_and_its_row_is_seen_on_one_line() -> None:
    [chunk] = _chunks(_sheet(["Records", "Kept"], ["Claims:\n~ Budgets\n\n~ Minutes", "20 years"]))

    assert chunk["text"].splitlines()[3] == (
        "<tr><td>Claims:<br/>~ Budgets<br/>~ Minutes</td><td>20 years</td></tr>"
    )
    assert chunk["seen"].splitlines()[2] == "Claims: ~ Budgets ~ Minutes\t20 years"
    assert seen(chunk["text"]) == chunk["seen"]


def test_a_cell_merged_over_rows_is_written_in_each_and_one_over_columns_once() -> None:
    rows = [["Site rules", "", ""], ["Warehouse", "Forklift", ""], ["", "Racking", "Monthly"]]
    [chunk] = _chunks(_sheet(*rows, merged=["A1:C1", "A2:A3"]))

    assert chunk["text"].splitlines() == [
        "<h1>Notes</h1>",
        "<table>",
        '<tr><td colspan="3">Site rules</td></tr>',
        "<tr><td>Warehouse</td><td>Forklift</td></tr>",
        "<tr><td>Warehouse</td><td>Racking</td><td>Monthly</td></tr>",
        "</table>",
    ]
    assert chunk["seen"] == "Notes\nSite rules\nWarehouse\tForklift\nWarehouse\tRacking\tMonthly"


def test_a_sign_a_cell_prints_is_written_as_html_writes_it_and_seen_as_printed() -> None:
    [chunk] = _chunks(_sheet(["Code", "Meaning"], ["A|B <5", "R&D"]))
    assert chunk["text"].splitlines()[3] == "<tr><td>A|B &lt;5</td><td>R&amp;D</td></tr>"
    assert chunk["seen"].splitlines()[2] == "A|B <5\tR&D"
    assert seen(chunk["text"]) == chunk["seen"]


@pytest.mark.parametrize("declared", ["table", "filter"])
def test_a_long_list_formatted_as_a_table_keeps_its_column_names_in_each_chunk(
    declared: str,
) -> None:
    rows = [["Hazard", "Control"], *([f"Hazard {n}", "Keep it clear. " * 20] for n in range(60))]
    named = {"name": "Register", "cell_range": "A1:B61", "columns": ["Hazard", "Control"]}
    options = {"tables": [named]} if declared == "table" else {"filter_range": "A1:B61"}
    chunks = _chunks(_sheet(*rows, **options))

    assert len(chunks) > 1
    titles = '<th scope="col">Hazard</th><th scope="col">Control</th>'
    head = f"<h1>Notes</h1>\n<table><thead><tr>{titles}</tr></thead>\n<tr><td>Hazard "
    assert all(c["text"].startswith(head) for c in chunks)
    assert all(len(c["seen"]) < CHUNK_SIZE * 1.1 for c in chunks)
    plain = _chunks(_sheet(*rows))
    named = "<td>Hazard</td><td>Control</td>"
    assert [c["text"].count(named) for c in plain] == [1, *[0] * (len(plain) - 1)]


def _passages(*pages: str) -> list[tuple[str, int, int]]:
    """The passages of these pages, each page break judged to cut one piece."""
    cut = chunk_pages(list(pages), dict.fromkeys(range(len(pages) - 1), "text"))
    return [(seen(c["text"]), c["page_start"], c["page_end"]) for c in cut]


def test_a_sentence_a_page_break_cuts_is_one_paragraph_in_the_passage_it_begins_in() -> None:
    first = "<p>The report informs. This</p><footer><p>Page 1 of 2</p></footer>"
    second = "<header><p>HSE</p></header><p>allows the authorities to act.</p><p>Next rule.</p>"
    found = _passages(first, second)
    assert found[0][1:] == (1, 2) and "This allows the authorities to act." in found[0][0]
    assert found[1][1:] == (2, 2) and "allows" not in found[1][0] and "Next rule." in found[1][0]


def test_a_sentence_cut_before_the_pages_notes_is_finished_before_them() -> None:
    first = "<p>Where a school does not have a</p><p><sup>10</sup> Section 89.</p>"
    first += "<footer><p>9</p></footer>"
    found = _passages(first, "<p>website, the governing body must publish it.</p>")
    assert found[0][0].split("\n")[:2] == [
        "Where a school does not have a website, the governing body must publish it.",
        "¹⁰ Section 89.",
    ]


@pytest.mark.parametrize(
    "end", ["<ul><li>■ a leakage of gas;</li></ul>", "<p>It could result in:</p>"]
)
def test_a_list_the_next_page_goes_on_with_is_whole_in_the_passage(end: str) -> None:
    first = f"<p>An engineer must report fittings that could cause harm.</p>{end}"
    second = "<ul><li>■ poor combustion; or</li><li>■ poor removal.</li></ul><h2>Exemptions</h2>"
    found = _passages(first, second)
    assert "■ poor combustion; or\n■ poor removal." in found[0][0] and found[0][2] == 2
    assert found[1][0] == "Exemptions"


def test_a_page_break_not_judged_to_cut_a_piece_keeps_each_page_to_its_passage() -> None:
    cut = chunk_pages(["<p>Report it.</p>", "<p>Keep a record.</p>"], {})
    assert [(seen(c["text"]), c["page_start"], c["page_end"]) for c in cut] == [
        ("Report it.", 1, 1),
        ("Keep a record.", 2, 2),
    ]


HEAD = "<thead><tr><th>Hazard</th><th>Action</th></tr></thead>"


@pytest.mark.parametrize("titled", [True, False], ids=["titles printed again", "untitled"])
def test_a_table_row_a_page_break_cuts_stands_with_its_first_half(titled: bool) -> None:
    first = (
        f"<table>{HEAD}<tbody><tr><td>Falls</td><td>Fit guards through</td></tr></tbody></table>"
    )
    second = (
        f"<table>{HEAD if titled else ''}<tbody><tr><td></td><td>the roof lights</td></tr>"
        "<tr><td>Fire</td><td>Test alarms</td></tr></tbody></table>"
    )
    [one, two] = chunk_pages([first, second], {0: "row"})
    assert seen(one["text"]).split("\n")[-2:] == ["Falls\tFit guards through", "\tthe roof lights"]
    assert (one["page_end"], seen(two["text"])) == (2, "Hazard\tAction\nFire\tTest alarms")


@pytest.mark.parametrize(
    "second",
    [
        "<figure><table><tr><td>Injury</td><td>28%</td></tr></table></figure>",
    ],
    ids=["a chart"],
)
def test_a_table_no_row_of_can_join_the_page_before_stays_on_its_page(second: str) -> None:
    first = f"<table>{HEAD}<tbody><tr><td>Falls</td><td>Fit guards</td></tr></tbody></table>"
    assert [c["page_end"] for c in chunk_pages([first, second], {0: "row"})] == [1, 2]


def test_what_a_page_break_carries_keeps_its_mark_of_nothing_confirming_it() -> None:
    first = "<p>It could result in:</p>"
    second = '<ul><li data-unconfirmed="">■ poor combustion.</li></ul><p>Report online.</p>'
    [one, two] = chunk_pages([first, second], {0: "text"})
    assert one["unconfirmed"] == [1] and "data-" not in one["text"]
    assert two["unconfirmed"] == []


def test_a_passage_knows_which_of_its_blocks_the_next_page_prints() -> None:
    first = "<p>It could result in:</p>"
    second = "<ul><li>■ poor combustion; or<ul><li>soot</li></ul></li></ul><p>Report online.</p>"
    [one, _] = chunk_pages([first, second], {0: "text"})
    assert (one["page_start"], one["page_end"], one["carried"]) == (1, 2, [1, 2])
    joined = chunk_pages(["<p>Staff must</p>", "<p>report it.</p>"], {0: "text"})[0]
    assert (joined["page_end"], joined["carried"]) == (2, [])
