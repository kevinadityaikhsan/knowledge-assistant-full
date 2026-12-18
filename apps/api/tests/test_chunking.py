from pathlib import Path

import pytest
from held import with_statements
from openpyxl.utils.cell import get_column_letter, range_boundaries

from knowledge_assistant.documents.spreadsheets import Cell, Sheet, read
from knowledge_assistant.indexing.changes import differing, sentences
from knowledge_assistant.indexing.chunking import CHUNK_SIZE, chunk_pages, chunk_sheets
from knowledge_assistant.tables.index import slices

WORKBOOKS = sorted((Path(__file__).parents[3] / "evaluation/documents").rglob("*.xlsx"))


def test_short_document_is_one_chunk_on_its_page() -> None:
    chunks = chunk_pages(["# Policy\n\nClaims are submitted within 30 days."])
    assert chunks == [
        {
            "text": "# Policy\n\nClaims are submitted within 30 days.",
            "page_start": 1,
            "page_end": 1,
            "section": "Policy",
        }
    ]


def _page(name: str) -> str:
    paragraph = (f"{name} paragraph sentence. " * 15).strip()
    return "\n\n".join([paragraph] * 30)


def test_short_pages_stay_separate_chunks() -> None:
    chunks = chunk_pages(["# Leave\n\nAnnual leave is 12 days.", "Sick leave needs a note."])

    assert [(c["page_start"], c["page_end"]) for c in chunks] == [(1, 1), (2, 2)]


def test_a_table_writing_one_merged_cell_in_each_row_stays_one_chunk() -> None:
    hazard = "Display screen equipment strains staff at a badly set workstation. " * 15
    rows = [f"| {hazard} | Action {n} | Manager |" for n in range(6)]
    page = "| Hazard | Action | Who |\n|---|---|---|\n" + "\n".join(rows)

    assert [c["text"] for c in chunk_pages([page])] == [page]


def test_long_pages_split_without_losing_or_repeating_text() -> None:
    pages = [_page("One"), _page("Two"), _page("Three")]
    chunks = chunk_pages(pages)

    assert all(c["page_start"] == c["page_end"] for c in chunks)
    assert [c["page_start"] for c in chunks] == sorted(c["page_start"] for c in chunks)
    assert len([c for c in chunks if c["page_start"] == 1]) > 1
    assert all(len(c["text"]) <= CHUNK_SIZE for c in chunks)
    assert "".join("".join(c["text"].split()) for c in chunks) == "".join("".join(pages).split())


def test_section_is_the_nearest_heading_above_even_on_an_earlier_page() -> None:
    pages = [
        "# Travel\n\n" + "Flights are booked by HR. " * 150,
        "Hotels are booked by Finance. " * 20,
        "## Hotels\n\n" + "Hotel caps apply per night. " * 150,
    ]
    chunks = chunk_pages(pages)

    assert chunks[0]["section"] == "Travel"
    assert next(c for c in chunks if c["page_start"] == 2)["section"] == "Travel"
    assert chunks[-1]["section"] == "Hotels"


def test_table_continuations_retain_column_headers_on_their_page() -> None:
    header = "| Area | Primary overall absence, % | Secondary overall absence, % |\n"
    separator = "|---|---:|---:|\n"
    rows = [f"| Local authority {i:03d} | 4.0 | 5.5 |" for i in range(400)]
    page = "# Table 9\n\n" + header + separator + "\n".join(rows)
    chunks = chunk_pages(["# Cover", page, "# Notes\n\nNot a table."])
    tables = [chunk for chunk in chunks if "Local authority" in chunk["text"]]
    assert len(tables) > 1
    assert all(header + separator in chunk["text"] for chunk in tables)
    assert all(chunk["section"] == "Table 9" for chunk in tables)
    assert all(chunk["page_start"] == chunk["page_end"] == 2 for chunk in tables)
    assert [row for chunk in tables for row in rows if row in chunk["text"]] == rows
    assert chunks[-1]["text"] == "# Notes\n\nNot a table."


def test_table_headers_do_not_cross_table_boundaries() -> None:
    first = "Item | Number\n--- | ---:\n" + "\n".join(f"A{i} | {i}" for i in range(400))
    second = "Reason | Percentage\n--- | ---:\n" + "\n".join(f"B{i} | {i}.0" for i in range(400))
    chunks = chunk_pages([first + "\n\n" + second])
    continuation = next(
        c["text"]
        for c in chunks
        if c["text"].startswith("Reason | Percentage\n") and "B399" in c["text"]
    )
    assert "Item | Number" not in continuation


def test_a_chunk_is_named_by_the_heading_over_most_of_its_text() -> None:
    pages = [
        "# Training\n\nFirst-aiders refresh their training every year.",
        "Safety Board\n\n## Suggested numbers\n\nOne first-aider for 25 to 50 employees.",
        "# Safety Board\n\n## Further reading\n\nThe guidance is available online.",
    ]
    sections = [chunk["section"] for chunk in chunk_pages(pages)]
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
            headers = {t["cell_range"].split(":")[0] for t in sheet.tables}
            lines = chunk["text"].splitlines()[1:]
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


def test_a_cell_merged_over_rows_is_written_in_each_and_one_over_columns_once() -> None:
    rows = [["Site rules", "", ""], ["Warehouse", "Forklift", ""], ["", "Racking", "Monthly"]]
    [chunk] = _chunks(_sheet(*rows, merged=["A1:C1", "A2:A3"]))

    assert chunk["text"].splitlines() == [
        "# Notes",
        "| Site rules |",
        "| Warehouse | Forklift |",
        "| Warehouse | Racking | Monthly |",
    ]


def test_a_long_list_formatted_as_a_table_keeps_its_column_names_in_each_chunk() -> None:
    rows = [["Hazard", "Control"], *([f"Hazard {n}", "Keep it clear. " * 20] for n in range(60))]
    named = {"name": "Register", "cell_range": "A1:B61", "columns": ["Hazard", "Control"]}
    chunks = _chunks(_sheet(*rows, tables=[named]))

    assert len(chunks) > 1
    assert all(c["text"].startswith("# Notes\n| Hazard | Control |\n| Hazard ") for c in chunks)
    assert all(len(c["text"]) < CHUNK_SIZE * 1.1 for c in chunks)
    plain = _chunks(_sheet(*rows))
    assert [c["text"].count("| Hazard | Control |") for c in plain] == [1, *[0] * (len(plain) - 1)]
