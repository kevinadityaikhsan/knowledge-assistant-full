"""Text split into its lines and its sentences, as Markdown reads them."""

import re

HEADING = re.compile(r"[ \t]*#{1,6}[ \t]")
TABLE_ROW = re.compile(r"[ \t]*\|")
# A printed bullet, which a document can repeat, or the number or letter that orders a list.
LIST_ITEM = re.compile(r"[ \t]*(?:[-*+]|[•▪■●◦‣]+|(?:\d+|[a-z]|[ivx]+)[.)])[ \t]", re.I)
# A sentence can open with emphasis, which Markdown marks with asterisks or underscores.
SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[*_]*[A-Z0-9(“\"])")
ABBREVIATIONS = {
    "e.g.",
    "i.e.",
    "etc.",
    "cf.",
    "vs.",
    "mr.",
    "mrs.",
    "ms.",
    "dr.",
    "no.",
    "p.",
    "pp.",
    "para.",
    "s.",
}


def sentences(text: str) -> list[str]:
    """The text's sentences, not split after an abbreviation such as e.g."""
    found: list[str] = []
    for piece in SENTENCE.split(text):
        if found and found[-1].split()[-1].lower().lstrip('("“') in ABBREVIATIONS:
            found[-1] += " " + piece
        else:
            found.append(piece)
    return found


def lines(text: str) -> list[str]:
    """The text's lines, each wrapped paragraph or list item on one, as Markdown reads them."""
    found: list[str] = []
    open_line = False
    for line in text.splitlines():
        # A heading and a table row take one line each, and a list item can run over several.
        whole = HEADING.match(line) or TABLE_ROW.match(line)
        if open_line and line.strip() and not whole and not LIST_ITEM.match(line):
            found[-1] = f"{found[-1].rstrip()} {line.strip()}"
            continue
        found.append(line)
        open_line = bool(line.strip()) and not whole
    return found
