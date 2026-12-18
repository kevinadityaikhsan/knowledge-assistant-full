"""Text split into its lines and its sentences, as Markdown reads them."""

import re
import unicodedata
from itertools import pairwise

from icu4py.breakers import SentenceBreaker
from icu4py.locale import Locale
from sacremoses import MosesTokenizer

HEADING = re.compile(r"[ \t]*#{1,6}[ \t]")
TABLE_ROW = re.compile(r"[ \t]*\|")
ORDINAL = r"(?:\d+|[a-z]|[ivx]+)"
# A printed bullet, which a document can repeat, or the number or letter that orders a list.
LIST_ITEM = re.compile(
    rf"[ \t]*(?:[-*+]|[•▪■●◦‣]+|[*_]*(?:\({ORDINAL}\)|{ORDINAL}[.)])[*_]*)[ \t]", re.I
)
# The root locale applies the Unicode sentence rules without any one language's exceptions.
ROOT = Locale("und")
# Markdown emphasis and a superscript close what they follow, as a bracket or quotation mark does.
CLOSING = re.compile(r"<sup>[^<]*</sup>|[*_]+")
# Moses's English abbreviations no sentence ends on, which Indonesian, without a list, writes alike.
MOSES = MosesTokenizer(lang="en")
NUMBERED = set(MOSES.NUMERIC_ONLY_PREFIXES)
LEADING = {prefix for prefix in MOSES.NONBREAKING_PREFIXES if not MOSES.has_numeric_only(prefix)}
OPENING = re.compile(r"^\W+")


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


def _leads(before: str, after: str) -> bool:
    """Whether `before` ends on an abbreviation leading into `after`, as a title or number sign."""
    word = before.rsplit(None, 1)[-1]
    if not word.endswith("."):
        return False
    prefix = OPENING.sub("", word[:-1])
    if prefix in NUMBERED:
        return any(char.isdecimal() for char in after.split(None, 1)[0])
    return prefix in LEADING


def sentences(text: str) -> list[str]:
    """The text's sentences, with what beside them holds no word or an abbreviation leads into."""
    found: list[str] = []
    start = 0
    for piece in SentenceBreaker(_closing(text), ROOT):
        part, start = text[start : start + len(piece)], start + len(piece)
        if found and (not (worded(part) and worded(found[-1])) or _leads(found[-1], piece)):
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
