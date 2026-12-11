"""The worksheet cells a query citation names as its reference."""

from knowledge_assistant.tables import cited_cells


def test_a_query_names_the_columns_it_read_in_the_rows_it_read() -> None:
    columns = [{"letter": "A"}, {"letter": "C"}]
    read = [(76, None), (77, None), (76, None)]
    assert cited_cells.query_cells(read, columns) == ["A76", "C76", "A77", "C77"]


def test_a_measure_names_the_cell_of_each_period_a_query_read() -> None:
    columns = [{"letter": "B"}, {"letter": ""}, {"letter": "", "letters": {"2018": "E"}}]
    read = [(9, "2018"), (9, "2019")]
    assert cited_cells.query_cells(read, columns) == ["B9", "E9"]


def test_a_query_that_read_too_many_rows_or_nothing_names_no_cells() -> None:
    many = [(row, None) for row in range(2, cited_cells.REFERENCE_ROWS + 3)]
    column = [{"letter": "A"}]
    assert cited_cells.query_cells(many, column) == []
    assert cited_cells.query_cells(many[:-1], column)[-1] == f"A{cited_cells.REFERENCE_ROWS + 1}"
    assert cited_cells.query_cells(None, column) == []
    assert cited_cells.query_cells([(4, None)], []) == []


def test_a_query_citation_carries_its_cells_and_a_passage_only_its_range() -> None:
    queried = {"worksheet": "T", "cell_range": "A1:C9", "chunk_id": None, "cells": []}
    assert cited_cells.sheet_fields(queried) == {
        "worksheet": "T",
        "cell_range": "A1:C9",
        "cells": [],
    }
    passage = {"worksheet": "Notes", "cell_range": "A2:B2", "chunk_id": "c"}
    assert cited_cells.sheet_fields(passage) == {"worksheet": "Notes", "cell_range": "A2:B2"}
    assert cited_cells.sheet_fields({"chunk_id": "c", "text": "x", "cells": ["A1"]}) == {}
