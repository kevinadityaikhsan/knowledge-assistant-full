"""Text split into its lines and its sentences, as Markdown reads them."""

import re
import unicodedata
from itertools import pairwise

from icu4py.breakers import SentenceBreaker
from icu4py.locale import Locale

HEADING = re.compile(r"[ \t]*#{1,6}[ \t]")
TABLE_ROW = re.compile(r"[ \t]*\|")
# A printed bullet, which a document can repeat, or the number or letter that orders a list.
LIST_ITEM = re.compile(r"[ \t]*(?:[-*+]|[•▪■●◦‣]+|[*_]*(?:\d+|[a-z]|[ivx]+)[.)][*_]*)[ \t]", re.I)
# The root locale applies the Unicode sentence rules without any one language's exceptions.
ROOT = Locale("und")
# Markdown emphasis and a superscript close what they follow, as a bracket or quotation mark does.
CLOSING = re.compile(r"<sup>[^<]*</sup>|[*_]+")


def worded(text: str) -> bool:
    """Whether the text holds a word, two letters in a row in any script."""
    kinds = (unicodedata.category(char)[0] in "LM" for char in text)
    return any(first and second for first, second in pairwise(kinds))


def unlabelled(text: str) -> str:
    """The text without the bullet or number that marks a list item, which a page can draw apart."""
    heading = HEADING.match(text)
    start = heading.end() if heading else 0
    label = LIST_ITEM.match(text, start)
    return text[:start] + text[label.end() :] if label else text


def _closing(text: str) -> str:
    # Each mark becomes a closing bracket of its own length, so the offsets still cut the text.
    text = CLOSING.sub(lambda found: ")" * len(found.group()), text)
    return "".join(
        ")" if unicodedata.decomposition(char).startswith("<super>") else char for char in text
    )


def sentences(text: str) -> list[str]:
    """The text's sentences, each with the label, mark or number beside it that holds no word."""
    found: list[str] = []
    start = 0
    for piece in SentenceBreaker(_closing(text), ROOT):
        part, start = text[start : start + len(piece)], start + len(piece)
        if found and not (worded(part) and worded(found[-1])):
            found[-1] += part
        else:
            found.append(part)
    return [part.strip() for part in found if part.strip()]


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
