"""What a page's file witnesses of its reading, and which blocks of the reading nothing confirms."""

import copy
import re
import unicodedata
from collections import defaultdict
from itertools import accumulate
from typing import NamedTuple

from bs4 import BeautifulSoup
from bs4.element import Tag

from knowledge_assistant.indexing.page_file import PageFile
from knowledge_assistant.shared.html import elements, meant, printed
from knowledge_assistant.shared.table_grid import laid_out
from knowledge_assistant.shared.text import folded

# A point or comma that doesn't stand between two digits, and so is no part of a number's value.
LOOSE = re.compile(r"(?<!\d)[.,]|[.,](?!\d)")
# Printed text's parts by Unicode class: letters, digits with points and commas between, a sign.
PART = re.compile(r"\d(?:[.,]?\d)*|[^\W\d_]+|\S")
# What a reading writes in place of text it can't read.
UNREADABLE = "[unreadable]"


def key_of(text: str) -> str:
    """The letters, digits and signs by which two writings of a text compare, 2.5 apart from 25."""
    # Folding writes a raised mark flat, as a file and a reading may raise it or not.
    kept = LOOSE.sub("", folded(text).casefold())
    return "".join(c for c in kept if c in ".," or c.isalnum() or _sign(c))


def _sign(c: str) -> bool:
    return unicodedata.category(c) in ("Sc", "Sm")


class _Printed(NamedTuple):
    """The keys of a page's printed parts run together, and where each part begins and ends."""

    keys: str
    edges: set[int]

    def holds(self, key: str) -> bool:
        """Whether the page prints `key` as whole parts, from the start of one to the end of one."""
        found = re.finditer(f"(?={re.escape(key)})", self.keys)
        return any(at.start() in self.edges and at.start() + len(key) in self.edges for at in found)


def _printed(file: PageFile) -> _Printed:
    keys = [key for part in PART.findall(folded(file.printed)) if (key := key_of(part))]
    return _Printed("".join(keys), set(accumulate(map(len, keys), initial=0)))


def _plain(tag: Tag) -> str:
    """A block's words and figures, a raised or lowered mark joined to its own."""
    tag = copy.copy(tag)
    for mark in tag.find_all(["sup", "sub"]):
        mark.unwrap()
    tag.smooth()
    return tag.get_text(" ")


def _runs(kind: str, tag: Tag, own: Tag) -> list[str]:
    """The keys a page must print each as one run in order: a row's cells, else the block whole."""
    # A file may print a row's cells apart and in another order than the reading.
    units = tag.find_all(["td", "th"], recursive=False) if kind == "row" else [own]
    return [key for unit in units if (key := key_of(_plain(unit)))]


def _row(tag: Tag) -> tuple[str, ...]:
    return tuple(key_of(printed(str(cell))) for cell in tag.find_all(["td", "th"], recursive=False))


def _lines(html: str) -> set[tuple[str, ...]]:
    """Each table's rows and columns as their cells' keys in order, as a table reads either way."""
    found: set[tuple[str, ...]] = set()
    for table in BeautifulSoup(html, "html.parser").find_all("table"):
        cells = laid_out(table)
        for axis in ("rows", "columns"):
            lines: dict[int, list[str]] = defaultdict(list)
            for cell in cells:
                lines[getattr(cell, axis).start].append(key_of(printed(str(cell.tag))))
            found |= {tuple(line) for line in lines.values()}
    return found


def rows(record: str) -> set[int]:
    """The places of the record's table rows among its blocks."""
    found = elements(BeautifulSoup(record, "html.parser"))
    return {n for n, (kind, _, _) in enumerate(found) if kind == "row"}


def picture_only(record: str, file: PageFile) -> set[int]:
    """The places of the reading's blocks that only the page's picture shows."""
    shown = _printed(file)
    found = set()
    for n, (kind, tag, own) in enumerate(elements(BeautifulSoup(record, "html.parser"))):
        witnessed = all(map(shown.holds, _runs(kind, tag, own)))
        if meant(kind, tag) or UNREADABLE in own.get_text() or not witnessed:
            found.add(n)
    return found


def unconfirmed(held: str, second: str, loose: set[int]) -> set[int]:
    """The blocks a second reading doesn't read alike: a picture-only one's words, a row's cells."""
    alike = _lines(second)
    others = {key_of(_plain(own)) for _, _, own in elements(BeautifulSoup(second, "html.parser"))}
    found = set()
    for n, (kind, tag, own) in enumerate(elements(BeautifulSoup(held, "html.parser"))):
        if kind == "row":
            alike_here = _row(tag) in alike
        else:
            # A block reads alike only where the second reading holds its words in the same order.
            alike_here = n not in loose or key_of(_plain(own)) in others
        if not alike_here or (n in loose and UNREADABLE in own.get_text()):
            found.add(n)
    return found
