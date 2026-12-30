"""Where a model's pointers land: a passage's places, its numbered words and a stretch's words."""

import re
from typing import NamedTuple

from bs4 import BeautifulSoup
from bs4.element import Tag
from pydantic import BaseModel, Field

from knowledge_assistant.indexing.statements import page_of, stored
from knowledge_assistant.shared.html import HEADINGS, cited, on_pages
from knowledge_assistant.shared.table_grid import laid_out, titles
from knowledge_assistant.shared.text import spelled

# The signs a sentence prints after a word, and the quotes it may enclose a name in.
CLOSING = ".,;:!?"
QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’"}


class Stretch(BaseModel):
    """Words of the input pointed to by number and named at both ends to check the numbers."""

    first: int = Field(description="The number of its first word.")
    first_word: str = Field(description="Its first word, as printed after that number.")
    last: int = Field(description="The number of its last word.")
    last_word: str = Field(description="Its last word, as printed after that number.")


class Unit(NamedTuple):
    """A text a stretch can point into, and where each of its words starts and ends."""

    text: str
    tokens: list[tuple[int, int]]


def tokens(text: str) -> list[tuple[int, int]]:
    """Where each word a stretch begins or ends at starts and ends: a run of printed characters."""
    return [found.span() for found in re.finditer(r"\S+", text)]


def _unit(text: str) -> Unit:
    return Unit(text, tokens(text))


class Numbering(NamedTuple):
    """Each word of a passage's fields and places by its number, and the words of each of them."""

    at: list[tuple[str, int]]
    units: dict[str, Unit]


# The summary model wrote the description, so a stretch in it confirms a claim but prints nothing.
WRITTEN = "description"


def fields(context: dict, chunk: dict) -> dict[str, str]:
    """The document and section a passage stands in, as the model reads them before it."""
    return {**context, "section": chunk.get("section") or "-"}


def _near(table: Tag) -> list[str]:
    """The places naming a table's cells: the heading over it, the block before it, its caption."""
    parts = [table.find_previous(HEADINGS), table.find_previous_sibling(), table.caption]
    found = [tag for part in parts if part is not None for tag in [part, *part.find_all(id=True)]]
    return [tag["id"] for tag in found if tag.get("id")]


class Place(NamedTuple):
    """What a cited place holds: its text, a cell's titles, rows and table, and if confirmed."""

    text: str
    titles: tuple[str, ...] = ()
    unconfirmed: bool = False
    page: int | None = None
    # Each page's words where a page break cuts the place, which a reader marks on each page.
    parts: tuple[dict, ...] = ()
    # The table rows a cell stands in, by table and row, so its row's other cells read with it.
    rows: frozenset[str] = frozenset()
    # The places of the heading, caption and text just before a cell's table, which name its cells.
    near: frozenset[str] = frozenset()


def places(chunk: dict) -> tuple[str, dict[str, Place]]:
    """The passage as a model cites it, and what each of its places holds, in reading order."""
    marked, texts, blocks, sources = cited(chunk["text"], stored(chunk))
    doubted = set(chunk.get("unconfirmed") or ())
    found = {}
    for key, text in texts.items():
        source, page = sources[key]
        shown = on_pages(source, page if page is not None else page_of(chunk, blocks[key]))
        found[key] = Place(
            text,
            unconfirmed=blocks[key] in doubted,
            page=shown["page"],
            parts=tuple(shown.get("parts", ())),
        )
    for at, table in enumerate(BeautifulSoup(marked, "html.parser").find_all("table")):
        near = frozenset(_near(table))
        cells = laid_out(table)
        for cell, over in zip(cells, titles(cells), strict=True):
            # A cell is cited whole or by each statement it holds, all read under its titles.
            held = [cell.tag.get("id")] + [
                span["id"] for span in cell.tag.find_all("span", id=True)
            ]
            lines = frozenset(f"{at}:{row}" for row in cell.rows)
            for key in [key for key in held if key in found]:
                found[key] = found[key]._replace(rows=lines)
                # A title's own titles say what it is, not what the value it names is.
                if cell.tag.name == "td":
                    found[key] = found[key]._replace(titles=tuple(over), near=near)
    return marked, found


def numbering(asked_fields: dict[str, str], shown: dict[str, Place]) -> Numbering:
    """The words of a passage's fields and then its places, numbered in the order a model reads."""
    texts = asked_fields | {key: place.text for key, place in shown.items()}
    units = {key: _unit(text) for key, text in texts.items()}
    return Numbering(
        [(key, n) for key, unit in units.items() for n in range(len(unit.tokens))], units
    )


def _marked(unit: Unit, first: int) -> str:
    """The unit's text with the number of each of its words before the word."""
    text, end = "", 0
    for n, (a, b) in enumerate(unit.tokens):
        text += f"{unit.text[end:a]}⟨{first + n}⟩{unit.text[a:b]}"
        end = b
    return text + unit.text[end:]


def asked(asked_fields: dict[str, str], marked: str, shown: dict[str, Place]) -> dict[str, str]:
    """The fields and the passage with each word after its number, as the model reads them."""
    found = numbering(asked_fields, shown)
    first: dict[str, int] = {}
    for at, (key, _) in enumerate(found.at):
        first.setdefault(key, at)
    soup = BeautifulSoup(marked, "html.parser")
    for tag in soup.find_all(id=True):
        if (key := tag["id"]) in shown and key in first:
            tag.clear()
            tag.append(_marked(found.units[key], first[key]))
    numbered = {key: _marked(found.units[key], first.get(key, 0)) for key in asked_fields}
    return numbered | {"passage": str(soup)}


def said(stretch: Stretch, found: Numbering, allowed: set[str] | None = None) -> tuple[str, str]:
    """A stretch's place and printed words, or a ValueError saying why it points to none."""
    span = f"words {stretch.first} to {stretch.last}"
    if not 0 <= stretch.first <= stretch.last < len(found.at):
        raise ValueError(f"{span} are not all numbered in the input")
    (key, a), (other, b) = found.at[stretch.first], found.at[stretch.last]
    if key != other:
        raise ValueError(f"{span} do not stand in one field, statement or cell")
    if allowed is not None and key not in allowed:
        raise ValueError(f"{span} stand in {key}, where the rules above do not place it")
    unit = found.units[key]
    for n, at, given in (
        (stretch.first, a, stretch.first_word),
        (stretch.last, b, stretch.last_word),
    ):
        word = unit.text[slice(*unit.tokens[at])]
        if spelled(word) != spelled(given):
            raise ValueError(f"word {n} is {word!r}, not {given!r}")
    start, end = unit.tokens[a][0], unit.tokens[b][1]
    if _halves(unit.text, start, end):
        raise ValueError(f"{span} hold one bracket of a pair that is printed with both")
    return key, unit.text[start:end]


def _pairs(text: str) -> list[tuple[int, int]]:
    """Where each bracket pair the text prints opens and closes."""
    opened: list[int] = []
    pairs = []
    for at, char in enumerate(text):
        if char in "([":
            opened.append(at)
        elif char in ")]" and opened:
            pairs.append((opened.pop(), at))
    return pairs


def _halves(text: str, start: int, end: int) -> bool:
    """Whether the stretch holds one bracket of a pair its place prints without the other."""
    return any((start <= a < end) != (start <= b < end) for a, b in _pairs(text))


def named(text: str) -> str:
    """A name's printed words without the signs its sentence prints after it or around it whole."""
    bare = text.rstrip(CLOSING)
    enclosed = (0, len(bare) - 1) in _pairs(bare) or (
        len(bare) > 1 and QUOTES.get(bare[0]) == bare[-1] and bare[0] not in bare[1:-1]
    )
    bare = bare[1:-1].strip() if enclosed else bare
    if not bare:
        return text
    return bare if bare == text else named(bare)
