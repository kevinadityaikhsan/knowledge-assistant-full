"""Compares recorded readings of the sample pages with their key, word by word and cell by cell."""

import argparse
import json
from collections import Counter
from pathlib import Path
from typing import NamedTuple

from bs4 import BeautifulSoup, Comment
from bs4.element import Tag

from knowledge_assistant.indexing.page_compare import PART
from knowledge_assistant.shared.html import elements, meant, row_cells
from knowledge_assistant.shared.table_grid import headers, laid_out
from knowledge_assistant.shared.text import squash

PAGES = Path(__file__).with_name("pages")
# A key's comment that names the words a reading may hold beyond the key, such as a logo's.
OPTIONAL = "optional:"
# A cell that prints a dash alone stands for nothing, which a reading may write empty.
NOTHING = ["-"]


def words(html: str) -> list[str]:
    """The words, numbers and signs a reader sees, folded as the app compares two writings."""
    return PART.findall(squash(html))


def _cell(cell: Tag) -> list[str]:
    found = words(str(cell))
    return [] if found == NOTHING else found


class Page(NamedTuple):
    """A key or a reading: every word in order, each block of text, each value with its titles."""

    flat: list[str]
    prose: list[list[str]]
    values: Counter


def parse(text: str) -> Page:
    flat: list[str] = []
    prose: list[list[str]] = []
    soup = BeautifulSoup(text, "html.parser")
    for kind, tag, own in elements(soup):
        # What a figure means repeats the words it prints, so it counts none of them.
        if meant(kind, tag):
            continue
        if kind == "row":
            flat += [word for cell in row_cells(tag) for word in _cell(cell)]
            continue
        found = words(str(own))
        flat += found
        prose.append(found)
    values: Counter = Counter()
    for table in soup.find_all("table"):
        cells = laid_out(table)
        for cell, heads in zip(cells, headers(cells), strict=True):
            if cell.tag.name == "td" and (value := _cell(cell.tag)):
                titles = frozenset(" ".join(words(str(head.tag))) for head in heads)
                values[(" ".join(value), titles)] += 1
    return Page(flat, prose, values)


def _optional(key: str) -> Counter:
    comments = BeautifulSoup(key, "html.parser").find_all(string=lambda s: isinstance(s, Comment))
    named = [str(c).strip()[len(OPTIONAL) :] for c in comments if c.strip().startswith(OPTIONAL)]
    return Counter(word for text in named for word in words(text))


def _broken(block: list[str], held: set[tuple[str, ...]], lost: Counter) -> list[str]:
    """The runs of three words of a key's block that the reading doesn't print together."""
    size = min(3, len(block))
    parts = (tuple(block[n : n + size]) for n in range(len(block) - size + 1))
    return [
        f"order: {' '.join(part)}"
        for part in parts
        if part not in held and not any(word in lost for word in part)
    ]


def faults(key_text: str, reading: str) -> list[str]:
    """Each difference between a page's key and its reading, one line each."""
    key, read = parse(key_text), parse(reading)
    wanted, given = Counter(key.flat), Counter(read.flat)
    lost = wanted - given
    added = given - wanted - _optional(key_text)
    flat = read.flat
    held = {tuple(flat[n : n + size]) for size in (1, 2, 3) for n in range(len(flat))}
    found = [f"lost: {word} x{count}" for word, count in lost.items()]
    found += [f"added: {word} x{count}" for word, count in added.items()]
    for block in key.prose:
        found += _broken(block, held, lost)
    # A value stands where the key places it: the same value under the same titles.
    for (value, titles), count in (key.values - read.values).items():
        found.append(f"cell: {value} | {' / '.join(sorted(titles))} x{count}")
    return found


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("readings", type=Path, help="A JSON file with each page's text by its name")
    args = parser.parse_args()
    readings = json.loads(args.readings.read_text(encoding="utf-8"))
    report = {
        name: faults((PAGES / f"{name}.html").read_text(encoding="utf-8"), text)
        for name, text in readings.items()
    }
    for name, found in report.items():
        print(f"{name}: {len(found)}", *found, sep="\n  ")
    print(f"{sum(map(bool, report.values()))} of {len(report)} pages differ from the key")


if __name__ == "__main__":
    main()
