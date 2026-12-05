"""The worksheet rows a citation shows, as cells with their sheet row and column."""

import json
import re
from collections.abc import Callable

# Rows and columns an excerpt keeps, enough to read a cited figure beside its labels.
ROWS = 40
COLUMNS = 16
# A cell of a passage row, such as B76="18", at the start of the row or after the cells before it.
CELL = re.compile(r'(?:^| \| )([A-Z]{1,3})(\d+)=("(?:[^"\\]|\\.)*")')
ROWS_START = "\nRows:\n"


def _column_index(letter: str) -> int:
    index = 0
    for char in letter:
        index = index * 26 + ord(char) - 64
    return index


def from_passage(text: str) -> dict | None:
    """The rows a worksheet passage lists, read from the cell coordinates each row line names."""
    rows: dict[int, dict[str, str]] = {}
    for line in text.rsplit(ROWS_START, 1)[-1].splitlines():
        cells = CELL.findall(line)
        if not cells:
            continue
        number = int(cells[0][1])
        rows.setdefault(number, {}).update(
            {letter: json.loads(value) for letter, row, value in cells if int(row) == number}
        )
    if not rows:
        return None
    letters = sorted({letter for cells in rows.values() for letter in cells}, key=_column_index)
    kept = list(rows.items())[:ROWS]
    return {
        "computed": False,
        "columns": [{"letter": letter, "header": ""} for letter in letters[:COLUMNS]],
        "rows": [
            {"row": number, "cells": [cells.get(letter, "") for letter in letters[:COLUMNS]]}
            for number, cells in kept
        ],
        "more": len(rows) > ROWS or len(letters) > COLUMNS,
    }


def from_result(found: dict, spell: Callable[[object, dict], object]) -> dict:
    """A query's rows as the sheet shows them, or as worked out when the query computes them."""
    described = found["columns"]
    shown = {c["stored"][:-6]: i for i, c in enumerate(described) if c["role"] == "shown"}
    row_at = next((i for i, c in enumerate(described) if c["role"] == "row"), None)
    kept = [i for i, c in enumerate(described) if c["role"] in ("label", "value")][:COLUMNS]

    def text(record: list, index: int) -> str:
        at = shown.get(described[index].get("stored") or "")
        if at is not None and record[at] is not None:
            return str(record[at])
        value = spell(record[index], described[index])
        return "" if value is None else str(value)

    return {
        "computed": bool(found.get("worked")),
        "columns": [
            {
                "letter": described[i]["letter"],
                "header": described[i]["label"] or described[i]["name"],
            }
            for i in kept
        ],
        "rows": [
            {
                "row": record[row_at] if row_at is not None else None,
                "cells": [text(record, i) for i in kept],
            }
            for record in found["rows"][:ROWS]
        ],
        "more": len(found["rows"]) > ROWS or found["truncated"],
    }


def joined(excerpts: list[dict], excerpt: dict) -> list[dict]:
    """The excerpts with one more query's, whose rows join those of an excerpt with its columns."""
    if not excerpt["rows"]:
        return excerpts
    same = next(
        (
            e
            for e in excerpts
            if e["columns"] == excerpt["columns"] and e["computed"] == excerpt["computed"]
        ),
        None,
    )
    if same is None:
        return [*excerpts, excerpt]
    # Worked-out results of other queries share columns without being rows of one table.
    if same["computed"] and same["rows"] != excerpt["rows"]:
        return [*excerpts, excerpt]
    if all(row in excerpt["rows"] for row in same["rows"]):
        # A later query holding every earlier row keeps its own order, which may be the sheet's.
        rows = list(excerpt["rows"])
    else:
        rows = [*same["rows"], *(row for row in excerpt["rows"] if row not in same["rows"])]
    if all(row["row"] is not None for row in rows):
        rows.sort(key=lambda row: row["row"])
    merged = {
        **same,
        "rows": rows[:ROWS],
        "more": same["more"] or excerpt["more"] or len(rows) > ROWS,
    }
    return [merged if e is same else e for e in excerpts]


def statement(excerpt: dict, row: dict) -> str:
    """One excerpt row as a sentence of its column names and values, for judging what it states."""
    return "; ".join(
        f"{column['header'] or column['letter']}: {cell}"
        for column, cell in zip(excerpt["columns"], row["cells"], strict=True)
        if cell
    )


def sheet_fields(source: dict) -> dict:
    """The worksheet, its cell range and the rows a citation of the source shows."""
    found = {key: source[key] for key in ("worksheet", "cell_range") if source.get(key)}
    if not found:
        return {}
    shown = source.get("excerpts")
    if shown is None and source.get("chunk_id") and source.get("text"):
        shown = [excerpt] if (excerpt := from_passage(source["text"])) else []
    return {**found, **({"excerpts": shown} if shown else {})}
