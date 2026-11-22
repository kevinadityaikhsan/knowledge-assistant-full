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


# Table pipes and Markdown emphasis, which the transcribed pages carry and quotes may leave out.
MARKUP = re.compile(r"[|*#`_>]")


CODE = re.compile(r"\b[A-Za-z][A-Za-z0-9]*(?:-[A-Za-z0-9]+)*-\d[A-Za-z0-9]*\b")


ARTICLES = {"the", "a", "an"}


def squash(text: str) -> str:
    """Text for comparison: Unicode-normalized, case-folded, without markup, single-spaced."""
    text = unicodedata.normalize("NFKC", text).translate(SYMBOLS)
    return " ".join(MARKUP.sub(" ", text).casefold().split())


def canonical(name: str) -> str:
    """A name without punctuation, articles, or the plural of its last word."""
    words = [w for w in re.sub(r"[^\w]+", " ", squash(name)).split() if w not in ARTICLES]
    if (
        words
        and len(words[-1]) > 3
        and words[-1][-1] == "s"
        and words[-1][-2:] not in {"ss", "us", "is"}
    ):
        words[-1] = words[-1][:-1]
    return " ".join(words)


def identity_key(name: str) -> str:
    """A form or document code when the name carries exactly one, otherwise the canonical name.
    Codes are read from the normalized name, so a typographic dash still joins one."""
    normalized = unicodedata.normalize("NFKC", name).translate(SYMBOLS)
    codes = {code.upper() for code in CODE.findall(normalized)}
    return f"code:{codes.pop()}" if len(codes) == 1 else canonical(name)


def identity_keys(names: list[str]) -> set[str]:
    """The identity keys of names; a name of only articles or punctuation has none."""
    return {key for name in names if (key := identity_key(name))}


def entity_id(space_id: str, key: str) -> str:
    return "ent_" + hashlib.sha1(f"{space_id}:{key}".encode()).hexdigest()[:16]


def pick_name(names: list[str]) -> str:
    """The most frequent name, the longest on a tie."""
    counts = Counter(names)
    return max(counts, key=lambda name: (counts[name], len(name)))
