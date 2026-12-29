"""A reading's tables set where the lines of their page hold them."""

import pytest
from bs4 import BeautifulSoup

from knowledge_assistant.indexing.page_file import DrawnCell
from knowledge_assistant.indexing.page_lines import placed


def table(*rows: str) -> str:
    return f"<table>{''.join(f'<tr>{row}</tr>' for row in rows)}</table>"


DRAWN = [
    DrawnCell(0, 1, 2, "Item"),
    DrawnCell(0, 1, 1, "2025"),
    DrawnCell(0, 1, 1, "2024"),
    DrawnCell(1, 1, 1, "Fees a."),
    DrawnCell(1, 1, 1, "Net"),
    DrawnCell(1, 1, 1, "17.8"),
    DrawnCell(1, 1, 1, "-"),
]


def test_the_lines_of_a_drawn_table_put_its_cells_in_place() -> None:
    titles = "<th>Item</th><th>2025</th><th>2024</th><th></th>"
    read = table(titles, "<td>a. Fees</td><td><b>Net</b></td><td>17.8</td><td></td>")
    first, second = BeautifulSoup(placed(read, [DRAWN]), "html.parser").find_all("tr")
    assert [(cell.text, cell.get("colspan")) for cell in first] == [
        ("Item", "2"),
        ("2025", None),
        ("2024", None),
    ]
    # A cell over one row and one column states no span, as HTML takes 1 for one it doesn't state.
    assert not any(cell.get("rowspan") for cell in first)
    # The reading's own words stay, and a sign alone is as the file prints it.
    assert [cell.text for cell in second] == ["a. Fees", "Net", "17.8", "-"] and second.b


def test_the_rows_of_a_drawn_table_stay_in_the_row_groups_they_were_read_in() -> None:
    titles = "<thead><tr><th>Item</th><th>2025</th><th>2024</th></tr></thead>"
    row = "<tbody><tr><td>a. Fees</td><td>Net</td><td>17.8</td><td>-</td></tr></tbody>"
    held = BeautifulSoup(placed(f"<table>{titles}{row}</table>", [DRAWN]), "html.parser")
    assert [group.name for group in held.table.find_all(recursive=False)] == ["thead", "tbody"]
    assert held.thead.th.text == "Item" and held.tbody.td.text == "a. Fees"


def test_a_caption_stays_with_the_table_that_its_lines_set() -> None:
    row = "<td>a. Fees</td><td>Net</td><td>17.8</td><td>-</td>"
    read = table("<th>Item</th><th>2025</th><th>2024</th>", row)
    read = read.replace("<table>", "<table><caption>Table 3: Fees</caption>")
    held = placed(read, [DRAWN])
    assert 'colspan="2"' in held and "Table 3: Fees" in held


@pytest.mark.parametrize(
    "row",
    [
        "<td>a. Fees</td><td>Net</td><td>18.7</td><td>-</td>",
        "<td>a. Fees</td><td>17.8</td><td>Net</td><td>-</td>",
        "<td>a. Fees □</td><td>□</td><td>Net</td><td>17.8</td><td>□</td><td>□</td>",
    ],
    ids=["another figure", "another order", "signs that the file lacks"],
)
def test_a_table_with_other_cells_than_the_drawn_one_keeps_its_own(row: str) -> None:
    read = table("<th>Item</th><th>2025</th><th>2024</th>", row)
    assert placed(read, [DRAWN]) == read


def test_a_table_without_lines_stays_as_it_was_read() -> None:
    read = table("<th>Item</th><th>2025</th>", "<td>Fees</td><td>17.8</td>")
    assert placed(read, []) == read
