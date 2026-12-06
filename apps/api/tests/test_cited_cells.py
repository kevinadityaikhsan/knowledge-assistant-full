"""The worksheet cells a query citation names as its reference."""

from knowledge_assistant.tables import cited_cells


def test_a_query_names_the_columns_it_read_in_the_rows_it_read() -> None:
    assert cited_cells.query_cells([76, 77, 76], ["A", "C"]) == ["A76", "C76", "A77", "C77"]


def test_a_query_that_read_too_many_rows_or_nothing_names_no_cells() -> None:
    many = list(range(2, cited_cells.REFERENCE_ROWS + 3))
    assert cited_cells.query_cells(many, ["A"]) == []
    assert cited_cells.query_cells(many[:-1], ["A"])[-1] == f"A{cited_cells.REFERENCE_ROWS + 1}"
    assert cited_cells.query_cells(None, ["A"]) == []
    assert cited_cells.query_cells([4], []) == []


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
