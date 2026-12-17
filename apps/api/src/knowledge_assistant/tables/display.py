"""How query results show their values: at their cells' decimals, apart where they differ."""

import math
import re

from knowledge_assistant.documents import notation, number_formats


def is_numeric(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def readable(value: object, places: int | None = None) -> object:
    """A value with the decimals its column shows, or its own where those would hide it."""
    if not isinstance(value, float) or not math.isfinite(value):
        return value
    rounded = round(value, places) if places else 0
    return rounded or round(value, number_formats.places(value))


def cell_places(column: dict, row: list, names: list[str]) -> int | None:
    """The decimals a cell shows: its displayed text's in a mixed column, else its column's."""
    if column.get("type") != "mixed":
        return column.get("places")
    beside = f"{column['name']}_shown"
    text = row[names.index(beside)] if beside in names else None
    if isinstance(text, str) and re.search(r"\d", text):
        return len(re.sub(r"[^\d.]", "", text).partition(".")[2])
    return None


def places(columns: list[dict], rows: list[list], names: list[str]) -> list[list[int | None]]:
    """The decimals of each cell, more for one measure where its values differ but show as one."""
    measures: dict[tuple, list[tuple[int, float, int]]] = {}
    for n, column in enumerate(columns):
        for row in rows if column.get("role") == "value" else []:
            if isinstance(row[n], float) and (own := cell_places(column, row, names)) is not None:
                measure = (column.get("type"), column.get("label"), column.get("unit"))
                measures.setdefault(measure, []).append((n, row[n], own))
    more = [0] * len(columns)
    for cells in measures.values():
        added = number_formats.apart([(value, own) for _, value, own in cells])
        for n, _, _ in cells:
            more[n] = added
    return [
        [
            _more(value, cell_places(c, row, names), m)
            for value, c, m in zip(row, columns, more, strict=True)
        ]
        for row in rows
    ]


def _more(value: object, own: int | None, more: int) -> int | None:
    """A cell's decimals with those added, never past the decimals its value has."""
    if own is None or not isinstance(value, float):
        return own
    return min(own + more, max(own, number_formats.decimals(value)))


def spelled(value: object, column: dict, places: int | None) -> object:
    """A measured value in English notation at the decimals its cell shows, labels as they are."""
    if column["role"] != "value" or not is_numeric(value):
        return value
    number = readable(value, places)
    # A value read at its column's decimals keeps them, so 4.0 is not written 4.
    if places and number == round(value, places):
        return notation.spelled(number, places)
    whole = isinstance(number, float) and number.is_integer()
    return notation.spelled(int(number) if whole else number)
