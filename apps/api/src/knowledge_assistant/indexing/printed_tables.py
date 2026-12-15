"""A page's tables, which the model writes in HTML, as the Markdown tables later steps read."""

import html
import re
from itertools import count

from bs4 import BeautifulSoup
from bs4.element import Tag

# An HTML table states which rows a cell spans, so the model copies it without assigning it to one.
TABLE = re.compile(r"\s*(<table\b.*?</table>)\s*", re.I | re.S)


def _text(cell: Tag) -> str:
    """The cell's lines in one Markdown cell, each list item and footnote mark kept apart."""
    for text in cell.find_all(string=True):
        text.replace_with(re.sub(r"\s+", " ", text))
    for item in cell.find_all("li"):
        item.insert(0, "• ")
    for line in cell.find_all(["br", "div", "hr", "li", "p"]):
        line.insert_before("\n")
        line.insert_after("\n")
    for mark in cell.find_all("sup"):
        mark.replace_with(f"<sup>{mark.get_text()}</sup>")
    lines = (line.strip() for line in cell.get_text().split("\n"))
    return "<br>".join(filter(None, lines))


def _table(source: str) -> str:
    """The table with a cell that spans rows in each, and one that spans columns in its first."""
    rows = BeautifulSoup(source, "html.parser").find_all("tr")
    grid: dict[tuple[int, int], str] = {}
    for row, line in enumerate(rows):
        for cell in line.find_all(["td", "th"]):
            column = next(free for free in count() if (row, free) not in grid)
            text = _text(cell)
            for down in range(int(cell.get("rowspan", 1))):
                for across in range(int(cell.get("colspan", 1))):
                    grid[row + down, column + across] = "" if across else text
    if not grid:
        return ""
    columns = range(max(column for _, column in grid) + 1)
    # shortcut: a | printed inside a cell adds a column, until the Markdown readers know an escape.
    lines = [
        f"| {' | '.join(grid.get((row, c), '') for c in columns)} |" for row in range(len(rows))
    ]
    return "\n".join([lines[0], "|" + "---|" * len(columns), *lines[1:]])


def markdown(page: str) -> str:
    """The page with its HTML tables as Markdown, in characters instead of HTML entities."""
    parts = TABLE.split(page)
    written = [_table(part) if n % 2 else html.unescape(part) for n, part in enumerate(parts)]
    return "\n\n".join(filter(None, written))
