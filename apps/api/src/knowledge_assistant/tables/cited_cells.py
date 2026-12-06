"""The worksheet cells a citation names as its reference: those a query read or a passage quotes."""

# Rows a reference names at most, beyond which the citation says it was worked out from the table.
REFERENCE_ROWS = 100


def query_cells(rows: list[int] | None, letters: list[str]) -> list[str]:
    """The cells of the columns a query read in the rows it read, none when it read too many."""
    if not rows or not letters or len(rows) > REFERENCE_ROWS:
        return []
    return [f"{letter}{row}" for row in dict.fromkeys(rows) for letter in letters]


def sheet_fields(source: dict) -> dict:
    """The worksheet and cell range a citation names, and the cells its query or passage reads."""
    found = {key: source[key] for key in ("worksheet", "cell_range") if source.get(key)}
    if found and source.get("cells") is not None:
        found["cells"] = source["cells"]
    return found
