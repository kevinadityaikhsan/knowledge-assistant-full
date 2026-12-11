"""The worksheet cells a citation names as its reference: those a query read or a passage quotes."""

# Rows a reference names at most, beyond which the citation says it was worked out from the table.
REFERENCE_ROWS = 100


def query_cells(read: list[tuple] | None, columns: list[dict]) -> list[str]:
    """The cells of the columns a query read in the rows it read, none when it read too many."""
    if not read or len(read) > REFERENCE_ROWS:
        return []
    cells = []
    for row, period in read:
        # A measure with a row per period lies in a worksheet column of its own for each.
        letters = [c["letters"].get(period) if c.get("letters") else c["letter"] for c in columns]
        cells += [f"{letter}{row}" for letter in letters if letter]
    return list(dict.fromkeys(cells))


def sheet_fields(source: dict) -> dict:
    """The worksheet and cell range a citation names, and the cells its query or passage reads."""
    found = {key: source[key] for key in ("worksheet", "cell_range") if source.get(key)}
    if found and source.get("cells") is not None:
        found["cells"] = source["cells"]
    return found
