"""How two writings of one text compare: the characters a reader sees, normalized one way."""

import re
import sys
import unicodedata

from knowledge_assistant.shared.html import printed

# Each dash Unicode defines, by its category Pd, reads as a hyphen, as the minus sign does.
DASHES = {chr(c): "-" for c in range(sys.maxunicode + 1) if unicodedata.category(chr(c)) == "Pd"}
# The curly quotes English and Indonesian print read as straight ones.
QUOTES = {"‘": "'", "’": "'", "“": '"', "”": '"'}
SYMBOLS = str.maketrans({**DASHES, "−": "-", **QUOTES})
RAISED = re.compile(r"[⁺⁻⁰¹²³⁴-⁹]+")
# A dash after a letter or digit joins words or a range, so only a free one is a sign.
NUMBER = re.compile(r"\^?(?:(?<!\w)[+-])?\d[\d.,]*")


def folded(text: str) -> str:
    """The text in Unicode's compatibility form, each dash a hyphen, each quote a straight one."""
    return unicodedata.normalize("NFKC", text).translate(SYMBOLS)


def spelled(word: str) -> str:
    """A printed word by its letters and digits, case aside, or by its signs if it has neither."""
    seen = folded(word).casefold()
    return "".join(char for char in seen if char.isalnum()) or seen


def squash(text: str) -> str:
    """Text for comparison as a reader sees it: folded, case-folded and single-spaced."""
    # Folding writes a raised digit as a plain one, which would make 109 of 10⁹.
    return " ".join(folded(RAISED.sub(r"^\g<0>", printed(text))).split()).casefold()


def numeric_tokens(text: str) -> set[str]:
    """The numbers in `text` with their separators, a raised one, as a footnote's mark, after ^."""
    return {number.rstrip(".,") for number in NUMBER.findall(squash(text))}
