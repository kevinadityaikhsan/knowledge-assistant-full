"""The worksheet rows a citation shows, read from a passage or kept from a query."""

from knowledge_assistant.tables import excerpts

PASSAGE = (
    "Worksheet: Notes; full range: A1:AA3; hidden: False.\n"
    'Opening rows (repeated context):\nA1="Notes"\n'
    "Footnotes (repeated context):\n\nRows:\n"
    'A2="Revised \\"r\\" figures" | B2="12" [formula: =IF(A1="x", 1, 2)] | AA2="far"\n'
    'A3="Provisional" | C3="" [hidden]'
)


def test_a_passage_lists_its_rows_by_cell_and_not_its_context_or_formulas() -> None:
    assert excerpts.from_passage(PASSAGE) == {
        "computed": False,
        "columns": [{"letter": letter, "header": ""} for letter in ("A", "B", "C", "AA")],
        "rows": [
            {"row": 2, "cells": ['Revised "r" figures', "12", "", "far"]},
            {"row": 3, "cells": ["Provisional", "", "", ""]},
        ],
        "more": False,
    }
    assert excerpts.from_passage("Rows:\nno cells here") is None


def test_a_long_passage_keeps_its_first_rows_and_says_more_exist() -> None:
    rows = "\n".join(f'A{n}="row {n}"' for n in range(1, excerpts.ROWS + 6))
    found = excerpts.from_passage(f"Rows:\n{rows}")
    assert found is not None and len(found["rows"]) == excerpts.ROWS and found["more"]


def test_a_query_shows_the_sheet_text_of_its_cells_and_a_computed_one_its_result() -> None:
    def column(name: str, role: str, letter: str | None, stored: str | None = None) -> dict:
        return {
            "name": name,
            "stored": stored or name,
            "role": role,
            "label": name.title(),
            "letter": letter,
            "places": 0,
        }

    stored = {
        "mode": "stored",
        "columns": [
            column("_row", "row", None),
            column("industry", "label", "A"),
            column("deaths", "value", "C"),
            column("deaths_shown", "shown", "C"),
        ],
        "rows": [[76, "Construction", 18.0, "18"], [77, "Farming", 23.0, None]],
        "truncated": False,
    }

    # Values are spelled as the answer writes them, and labels stay as they are.
    def spell(value: object, column: dict) -> object:
        return f"<{value}>" if column["role"] == "value" else value

    assert excerpts.from_result(stored, spell) == {
        "computed": False,
        "columns": [{"letter": "A", "header": "Industry"}, {"letter": "C", "header": "Deaths"}],
        "rows": [
            {"row": 76, "cells": ["Construction", "18"]},
            {"row": 77, "cells": ["Farming", "<23.0>"]},
        ],
        "more": False,
    }
    worked = {
        "mode": "computed",
        "worked": True,
        "columns": [column("total", "value", None)],
        "rows": [[227]],
        "truncated": True,
    }
    assert excerpts.from_result(worked, lambda value, _: value) == {
        "computed": True,
        "columns": [{"letter": None, "header": "Total"}],
        "rows": [{"row": None, "cells": ["227"]}],
        "more": True,
    }


def test_only_a_worksheet_citation_carries_sheet_fields() -> None:
    passage = {"worksheet": "Notes", "cell_range": "A2:AA3", "chunk_id": "c", "text": PASSAGE}
    assert excerpts.sheet_fields(passage)["excerpts"][0]["rows"][0]["row"] == 2
    kept = {"worksheet": "T", "cell_range": "A1:C9", "chunk_id": None, "text": "x", "excerpts": []}
    assert excerpts.sheet_fields(kept) == {"worksheet": "T", "cell_range": "A1:C9"}
    assert excerpts.sheet_fields({"chunk_id": "c", "text": PASSAGE}) == {}


def rows(*years: str, number: bool = True) -> dict:
    return {
        "computed": False,
        "columns": [{"letter": "A", "header": "Year"}, {"letter": "E", "header": "Deaths"}],
        "rows": [
            {"row": 10 + int(year[-2:]) if number else None, "cells": [year, year[-2:]]}
            for year in years
        ],
        "more": False,
    }


def test_queries_on_one_sheet_join_their_rows_into_one_table_once_each() -> None:
    first = excerpts.joined([], rows("2022/23", "2023/24", "2025/26"))
    both = excerpts.joined(first, rows("2022/23", "2023/24", "2024/25", "2025/26"))
    assert both == [rows("2022/23", "2023/24", "2024/25", "2025/26")]
    unnumbered = excerpts.joined(
        excerpts.joined([], rows("2025/26", number=False)), rows("2022/23", "2025/26", number=False)
    )
    assert unnumbered == [rows("2022/23", "2025/26", number=False)]
    apart = excerpts.joined(
        excerpts.joined([], rows("2025/26", number=False)), rows("2022/23", number=False)
    )
    assert apart == [rows("2025/26", "2022/23", number=False)]
    assert excerpts.joined(first, {**rows(), "rows": []}) == first


def test_worked_out_results_of_different_queries_stay_apart() -> None:
    total = {"computed": True, "columns": [{"letter": None, "header": "Total"}], "more": False}
    one, other = (
        {**total, "rows": [{"row": None, "cells": ["227"]}]},
        {**total, "rows": [{"row": None, "cells": ["35"]}]},
    )
    assert excerpts.joined(excerpts.joined([], one), other) == [one, other]
    assert excerpts.joined([one], one) == [one]
