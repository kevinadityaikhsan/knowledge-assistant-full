"""Each cell's header cells, as the HTML standard's algorithm assigns them."""

import pytest
from bs4 import BeautifulSoup
from bs4.element import Tag

from knowledge_assistant.shared.table_grid import (
    formed,
    headers,
    laid_out,
    one_grid,
    scope_of,
    span,
)


def titles(table: str) -> dict[str, list[str]]:
    """The texts of each named cell's header cells."""
    cells = laid_out(BeautifulSoup(table, "html.parser").table)
    found = zip(cells, headers(cells), strict=True)
    return {cell.text: [head.text for head in heads] for cell, heads in found}


def test_a_title_over_several_columns_heads_each_of_them() -> None:
    found = titles(
        "<table><thead><tr><th scope='col' colspan='2'>2025</th></tr>"
        "<tr><th scope='col'>Stage 1</th><th scope='col'>Stage 2</th></tr></thead>"
        "<tbody><tr><td>10</td><td>20</td></tr></tbody></table>"
    )
    assert found["10"] == ["Stage 1", "2025"] and found["20"] == ["Stage 2", "2025"]


def test_a_column_group_title_outside_a_column_group_heads_no_cell() -> None:
    found = titles(
        "<table><tr><th scope='colgroup' colspan='2'>2025</th></tr>"
        "<tr><td>10</td><td>20</td></tr></table>"
    )
    assert found["10"] == [] and found["20"] == []


def test_a_row_group_title_heads_only_the_rows_of_its_own_group() -> None:
    found = titles(
        "<table><thead><tr><th>Indication</th><th>Dose</th></tr></thead>"
        "<tbody><tr><th scope='rowgroup' colspan='2'>Ertapenem</th></tr>"
        "<tr><th scope='row'>Adult</th><td>1 g</td></tr></tbody>"
        "<tbody><tr><th scope='rowgroup' colspan='2'>Doripenem</th></tr>"
        "<tr><th scope='row'>Child</th><td>500 mg</td></tr></tbody></table>"
    )
    assert found["1 g"] == ["Adult", "Dose", "Ertapenem"]
    assert found["500 mg"] == ["Child", "Dose", "Doripenem"]


def test_a_title_row_heads_the_rows_below_it_until_the_next_of_its_width() -> None:
    found = titles(
        "<table><tr><th>Item</th><th>2025</th></tr>"
        "<tr><th colspan='2'>Capital</th></tr><tr><td>Tier 1</td><td>5</td></tr>"
        "<tr><th colspan='2'>Leverage</th></tr><tr><td>Ratio</td><td>4</td></tr></table>"
    )
    assert found["5"] == ["Capital", "2025"] and found["4"] == ["Leverage", "2025"]


def test_a_title_of_row_titles_heads_them_and_reaches_their_values_through_them() -> None:
    found = titles(
        "<table><tr><th scope='col'>Indication</th><th scope='col'>Dose</th></tr>"
        "<tr><th scope='row'>Adult</th><td>1 g</td></tr></table>"
    )
    assert found["Adult"] == ["Indication"] and found["1 g"] == ["Adult", "Dose"]


@pytest.mark.parametrize("empty", ["<th></th>", "<th> </th>"])
def test_an_empty_title_heads_no_cell(empty: str) -> None:
    found = titles(
        f"<table><tr>{empty}<th>Dose</th></tr><tr><th>Adult</th><td>1 g</td></tr></table>"
    )
    assert found["1 g"] == ["Adult", "Dose"]


def test_a_cells_titles_read_as_a_phrase_group_then_row_then_column() -> None:
    from knowledge_assistant.shared.table_grid import titles

    table = BeautifulSoup(
        "<table><thead><tr><th></th><th>CRRT</th></tr></thead>"
        '<tbody><tr><th scope="rowgroup" colspan="2">Linezolid</th></tr>'
        '<tr><th scope="row">Adults</th><td>600 mg</td></tr></tbody></table>',
        "html.parser",
    ).table
    cells = laid_out(table)
    assert dict(zip((cell.text for cell in cells), titles(cells), strict=True))["600 mg"] == [
        "Linezolid",
        "Adults",
        "CRRT",
    ]


def _formed(table: str) -> list[tuple[str, range, range]]:
    return [(cell.text, cell.rows, cell.columns) for cell in laid_out(_table(table))]


def _table(table: str) -> Tag:
    return BeautifulSoup(table, "html.parser").table


@pytest.mark.parametrize(
    ("stated", "read"),
    [(None, None), ("2", 2), (" +3", 3), ("4 cells", 4), ("-0", 0), ("-1", None), ("٣", None)],
)
def test_a_span_is_read_by_the_standards_rules_for_non_negative_integers(
    stated: str | None, read: int | None
) -> None:
    assert span(stated) == read


def test_a_span_of_no_rows_grows_to_the_end_of_its_row_group() -> None:
    found = _formed(
        "<table><tbody><tr><td rowspan='0'>A</td><td>B</td></tr><tr><td>C</td></tr></tbody>"
        "<tbody><tr><td>D</td><td>E</td></tr></tbody></table>"
    )
    assert found[0] == ("A", range(0, 2), range(0, 1))
    assert found[3] == ("D", range(2, 3), range(0, 1))


def test_cells_that_overlap_are_a_model_error_of_the_standard() -> None:
    table = _table(
        "<table><tr><td>A</td><td rowspan='2'>B</td><td>C</td></tr>"
        "<tr><td colspan='2'>D</td><td>E</td></tr></table>"
    )
    assert formed(table).errors and not one_grid(table)


def test_a_span_past_the_tables_rows_adds_rows_where_no_cell_starts() -> None:
    table = _table("<table><tr><td rowspan='3'>A</td><td>B</td></tr></table>")
    assert _formed(str(table))[0][1] == range(0, 3) and formed(table).errors


def test_a_column_only_a_span_covers_is_a_model_error_of_the_standard() -> None:
    assert formed(_table("<table><tr><td colspan='2'>A</td></tr></table>")).errors


def test_a_table_whose_rows_cover_each_column_once_is_one_grid() -> None:
    table = _table(
        "<table><thead><tr><th colspan='2'>2025</th></tr></thead>"
        "<tbody><tr><td>1</td><td>2</td></tr><tr><td rowspan='2'>3</td><td>4</td></tr>"
        "<tr><td>5</td></tr></tbody></table>"
    )
    assert one_grid(table)


@pytest.mark.parametrize(
    ("stated", "read"), [("row", "row"), ("RowGroup", "rowgroup"), (" row", "auto")]
)
def test_a_scope_is_matched_as_html_matches_a_keyword(stated: str, read: str) -> None:
    assert scope_of(_table(f'<table><tr><th scope="{stated}">A</th></tr></table>').th) == read


def test_a_tables_foot_is_formed_after_its_body() -> None:
    found = _formed(
        "<table><tfoot><tr><td>Total</td></tr></tfoot><tbody><tr><td>A</td></tr></tbody></table>"
    )
    assert found == [("A", range(0, 1), range(0, 1)), ("Total", range(1, 2), range(0, 1))]


def test_rows_a_table_holds_directly_are_one_run_whatever_stands_between_them() -> None:
    found = _formed(
        "<table><tr><td rowspan='0'>A</td><td>B</td></tr><caption>Note</caption>"
        "<tr><td>C</td></tr></table>"
    )
    assert found[0] == ("A", range(0, 2), range(0, 1))
