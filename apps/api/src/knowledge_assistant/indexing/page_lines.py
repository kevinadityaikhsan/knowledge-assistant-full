"""The tables of a page's reading, their cells set where the page's drawn lines hold them."""

from collections import Counter
from collections.abc import Iterable

from bs4 import BeautifulSoup
from bs4.element import Tag

from knowledge_assistant.indexing.page_compare import key_of
from knowledge_assistant.indexing.page_file import DrawnCell
from knowledge_assistant.shared.table_grid import row_group


def _grouped(page: BeautifulSoup, lines: list[Tag], groups: list[Tag | None]) -> list[Tag]:
    """The rows, each run of rows read in one row group inside a copy of that group's element."""
    parts: list[Tag] = []
    held: Tag | None = None
    for at, (line, group) in enumerate(zip(lines, groups, strict=True)):
        if group is None:
            parts.append(line)
        else:
            if not at or groups[at - 1] is not group:
                held = page.new_tag(group.name)
                parts.append(held)
            held.append(line)
    return parts


def _place(table: Tag, drawn: list[DrawnCell]) -> None:
    """Sets the table's cells where the page's lines hold them, titles and row groups as read."""
    own = iter([tag for tag in table.find_all(["td", "th"]) if key_of(tag.get_text())])
    page = BeautifulSoup("", "html.parser")
    lines = [page.new_tag("tr") for _ in range(max(cell.row for cell in drawn) + 1)]
    groups: list[Tag | None] = [None] * len(lines)
    found = [False] * len(lines)
    for cell in drawn:
        # A cell of signs alone, such as a dash for nothing, is written as the file prints it.
        signs = page.new_tag("td", string=cell.text)
        tag = next(own) if key_of(cell.text) else signs
        if tag is not signs and not found[cell.row]:
            groups[cell.row], found[cell.row] = row_group(tag), True
        tag.extract()
        for name, span in (("rowspan", cell.rows), ("colspan", cell.columns)):
            tag.attrs.pop(name, None)
            if span > 1:
                tag[name] = str(span)
        lines[cell.row].append(tag)
    # A row of signs alone is in the group of the row above it.
    for at in range(1, len(lines)):
        if not found[at]:
            groups[at] = groups[at - 1]
    parts = _grouped(page, lines, groups)
    # A caption is no row of the table and stays above them.
    for part in table.find_all(["thead", "tbody", "tfoot", "tr"]):
        part.decompose()
    table.extend(parts)


def _digits(text: str) -> str:
    return "".join(filter(str.isdigit, text))


def _same(read: str, drawn: str) -> bool:
    """Whether a drawn cell holds the reading's cell, short only of what a file's text can lack."""
    # A file's text lacks a glyph it maps to no character, and one camelot sets past a cell's lines.
    return _digits(read) == _digits(drawn) and Counter(drawn) <= Counter(read)


def _split(texts: Iterable[str]) -> tuple[list[str], int]:
    """The keys of the cells with words or figures, and how many cells hold signs alone."""
    keys = [key_of(text) for text in texts if text.strip()]
    return [key for key in keys if key], keys.count("")


def _drawn(table: Tag, tables: list[list[DrawnCell]]) -> list[DrawnCell] | None:
    """The one drawn table that holds the same cells in the same order, so only places differ."""
    read, signs = _split(tag.get_text() for tag in table.find_all(["td", "th"]))
    found = []
    for drawn in tables:
        words, others = _split(cell.text for cell in drawn)
        # A sign that is drawn rather than written, such as a box to tick, is in the reading only.
        if read and len(words) == len(read) and signs <= others and all(map(_same, read, words)):
            found.append(drawn)
    return found[0] if len(found) == 1 else None


def placed(record: str, tables: list[list[DrawnCell]]) -> str:
    """The record with each table that the page draws in lines set as they hold it."""
    page = BeautifulSoup(record, "html.parser")
    for table in page.find_all("table"):
        if drawn := _drawn(table, tables):
            _place(table, drawn)
    return str(page)
