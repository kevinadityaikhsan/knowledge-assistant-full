"""The tables of retrieved passages, read into typed tables that queries can join."""

from collections.abc import Iterator
from itertools import islice

from bs4 import BeautifulSoup
from bs4.element import Tag

from knowledge_assistant.documents import notation
from knowledge_assistant.shared.html import HEADINGS, printed
from knowledge_assistant.shared.table_grid import Cell, headers, laid_out, row_group
from knowledge_assistant.tables.structure import Column, plain, slug

# Passage tables a question's workspace holds, from the best-ranked passages first.
MAX_TABLES = 6
MAX_ROWS = 100


def read(
    header: list[str],
    rows: list[list[str]],
    around: str = "",
    groups: list[str | None] | None = None,
) -> tuple[list[Column], list[dict]] | None:
    """A table's typed columns and stored rows, or None when it holds no clean numbers."""
    width = len(header)
    found = [
        ((row + [""] * width)[:width], group)
        for row, group in zip(rows, groups or [None] * len(rows), strict=True)
        if any(row)
    ][:MAX_ROWS]
    grid = [row for row, _ in found]
    if width < 2 or not grid:
        return None
    # A star after a figure is no digit of it, whatever it marks, so only its shown text keeps it.
    figures = [[cell.rstrip("* ") for cell in row] for row in grid]
    mark = notation.decimal_mark((row[at] for row in figures for at in range(1, width)), around)
    if mark is None:
        return None
    columns, seen, numeric = [], {"_row"}, {}
    for at, name in enumerate(header):
        text = plain(name) or f"Column {at + 1}"
        column_name = slug(text) or f"column_{at + 1}"
        while column_name in seen or column_name.endswith("_shown"):
            column_name = f"{column_name}_{at + 1}"
        seen.add(column_name)
        texts = [row[at] for row in figures]
        values = [
            None if notation.numberless(cell) else notation.number(cell, mark) for cell in texts
        ]
        clean = (
            at > 0
            and any(v is not None for v in values)
            and all(
                v is not None or notation.numberless(cell)
                for v, cell in zip(values, texts, strict=True)
            )
        )
        # A column's header and printed cells tell the answering model its unit and period.
        if clean:
            numeric[at] = values
            columns.append(Column("", column_name, text, "measure", text))
        else:
            columns.append(Column("", column_name, text, "category" if at == 0 else "text", text))
    if not numeric:
        return None
    records = []
    for number, (row, group) in enumerate(found, 1):
        record: dict = {
            "_row": number,
            "row_kind": "data",
            "row_group": group,
            "row_hidden": False,
            "row_unit": None,
        }
        for at, column in enumerate(columns):
            if at in numeric:
                record[column.name] = numeric[at][number - 1]
                record[f"{column.name}_shown"] = None if not row[at].strip() else row[at]
            else:
                record[column.name] = row[at] or None
        records.append(record)
    return columns, records


def _text(cell: Cell | None) -> str:
    return printed(str(cell.tag)) if cell else ""


def _placed(heads: list[Cell]) -> list[Cell]:
    """Header cells once each, in the order the table sets them, top row first."""
    found = {id(head): head for head in heads}.values()
    return sorted(found, key=lambda head: (head.rows.start, head.columns.start))


def _grid(table: Tag) -> tuple[list[str], list[list[str]], list[str | None]]:
    """The titles over each column, the rows of values, and the title of each row's group."""
    cells = laid_out(table)
    places: dict[int, dict[int, Cell]] = {}
    for cell in cells:
        for row in cell.rows:
            places.setdefault(row, {}).update(dict.fromkeys(cell.columns, cell))
    width = max((max(line) + 1 for line in places.values()), default=0)
    data = [
        row
        for row, line in sorted(places.items())
        if any(c.tag.name == "td" for c in line.values())
    ]
    if not data:
        return [""] * width, [], []
    # A table's head holds its column labels, as `thead` does, else the rows above its values.
    if table.find("thead", recursive=False) is not None:
        head = {
            id(c)
            for c in cells
            if (group := row_group(c.tag)) is not None and group.name == "thead"
        }
    else:
        head = {id(c) for c in cells if c.rows.stop <= data[0]}
    # The header cells the standard gives each cell above its row, a row's own titles being values.
    above = [
        [h for h in heads if h.rows.stop <= cell.rows.start]
        for cell, heads in zip(cells, headers(cells), strict=True)
    ]
    titles: list[list[Cell]] = [[] for _ in range(width)]
    groups: dict[int, list[Cell]] = {row: [] for row in data}
    for cell, heads in zip(cells, above, strict=True):
        if cell.rows.start not in groups:
            continue
        for column in cell.columns:
            titles[column] += [h for h in heads if id(h) in head and column in h.columns]
        if cell.tag.name == "td":
            groups[cell.rows.start] += [h for h in heads if id(h) not in head]
    rows = [[_text(places[row].get(column)) for column in range(width)] for row in data]
    named = [" / ".join(dict.fromkeys(filter(None, map(_text, _placed(t))))) for t in titles]
    found = [" ".join(filter(None, map(_text, _placed(groups[row])))) or None for row in data]
    return named, rows, found


def _found(sources: list[dict]) -> Iterator[dict]:
    """Each table of a page's passage that reads as one, under its caption or nearest heading."""
    for number, source in enumerate(sources, 1):
        text = "" if source.get("worksheet") else source.get("text") or ""
        for table in BeautifulSoup(text, "html.parser").find_all("table"):
            if table.find_parent("table"):
                continue
            header, rows, groups = _grid(table)
            found = read(header, rows, printed(text), groups)
            if found is None:
                continue
            named = table.caption or table.find_previous(HEADINGS)
            yield {
                "source": number,
                "document_id": source["document_id"],
                "filename": source["filename"],
                "page": source.get("page_start"),
                "title": plain(printed(str(named)) if named else source.get("section") or ""),
                "columns": found[0],
                "rows": found[1],
            }


def passage_tables(sources: list[dict]) -> list[dict]:
    """The tables of passages as `p1`, `p2` ..., each with its passage's source number."""
    tables = islice(_found(sources), MAX_TABLES)
    return [{"alias": f"p{number}", **table} for number, table in enumerate(tables, 1)]
