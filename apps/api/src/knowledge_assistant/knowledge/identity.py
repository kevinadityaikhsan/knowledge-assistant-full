"""How entity names become identity keys and entity IDs, so every mention of one entity meets."""

import hashlib
import re
import unicodedata
from collections import Counter

SYMBOLS = str.maketrans(
    {
        "‐": "-",
        "‑": "-",
        "‒": "-",
        "–": "-",
        "—": "-",
        "−": "-",
        "‘": "'",
        "’": "'",
        "“": '"',
        "”": '"',
    }
)


# Table pipes, cell line breaks, emphasis, code marks and rules, which quotes leave out.
MARKUP = re.compile(r"[|*#`_]+|-{3,}|<br\s*/?>", re.I)
# A blockquote marker opens a line, and a > before a number there is a comparison.
QUOTE_MARK = re.compile(r"^[ \t]*(?:>[ \t]?)+(?![ \t]*=?[ \t]*[-+]?[$£€¥]?[\d.])", re.M)


CODE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*-\d[A-Za-z0-9]*\b")


ARTICLES = {"the", "a", "an"}
# A dash after a letter or digit joins words or a range, so only a free one is a sign.
NUMBER = re.compile(r"(?:(?<!\w)[+-])?\d[\d.,]*")
# Footnote marks, which Unicode normalization would turn into digits of the number before them.
SUPERSCRIPTS = str.maketrans("", "", "⁰¹²³⁴⁵⁶⁷⁸⁹")


def unquoted(text: str) -> str:
    """Text without the blockquote markers that open its lines."""
    return QUOTE_MARK.sub(" ", text)


def unmarked(text: str, quoted: bool = True) -> str:
    """Text without Markdown markup, single-spaced, keeping a > that compares."""
    return " ".join(MARKUP.sub(" ", unquoted(text) if quoted else text).split())


def squash(text: str) -> str:
    """Text for comparison: Unicode-normalized, case-folded, without markup, single-spaced."""
    return unmarked(unicodedata.normalize("NFKC", text).translate(SYMBOLS)).casefold()


def numeric_tokens(text: str) -> set[str]:
    """The numbers in `text` with their separators, which must match the source's format."""
    return {number.rstrip(".,") for number in NUMBER.findall(squash(text.translate(SUPERSCRIPTS)))}


def canonical(name: str) -> str:
    """A name without punctuation, articles, or the plural of its last word."""
    words = [w for w in re.sub(r"[^\w]+", " ", squash(name)).split() if w not in ARTICLES]
    if words and len(words[-1]) > 4 and words[-1].endswith("ies"):
        words[-1] = words[-1][:-3] + "y"
    elif (
        words
        and len(words[-1]) > 3
        and words[-1][-1] == "s"
        and words[-1][-2:] not in {"ss", "us", "is"}
    ):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def identity_key(name: str) -> str:
    """The one form or document code the normalized name carries, or else its canonical name."""
    normalized = unicodedata.normalize("NFKC", name).translate(SYMBOLS)
    codes = {code.upper() for code in CODE.findall(normalized)}
    return f"code:{codes.pop()}" if len(codes) == 1 else canonical(name)


def identity_keys(names: list[str]) -> set[str]:
    """The identity keys of names, of which a name of only articles or punctuation has none."""
    return {key for name in names if (key := identity_key(name))}


def entity_id(space_id: str, key: str) -> str:
    return "ent_" + hashlib.sha1(f"{space_id}:{key}".encode()).hexdigest()[:16]


def pick_name(names: list[str]) -> str:
    """The most frequent name, the longest on a tie."""
    counts = Counter(names)
    return max(counts, key=lambda name: (counts[name], len(name)))
