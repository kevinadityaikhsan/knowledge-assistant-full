"""Numbers as people write them, 1,250.5 in English and 1.250,5 in Indonesian."""

import re
import sys
import unicodedata
from collections.abc import Iterable

import pycountry

# The mark before the decimals in each answer language.
SWAP = str.maketrans(".,", ",.")
# A currency is written as a symbol, a letter prefix and symbol as in NT$, an ISO 4217 code or Rp.
SYMBOLS = re.escape(
    "".join(c for c in map(chr, range(sys.maxunicode + 1)) if unicodedata.category(c) == "Sc")
)
CODES = "|".join(sorted(currency.alpha_3 for currency in pycountry.currencies))
SIGN = rf"[A-Z]{{0,3}}[{SYMBOLS}]|(?:{CODES})|Rp\.?"
CURRENCY = re.compile(rf"^(?:(?:{SIGN})\s?)?(?P<core>.+?)(?:\s?(?:{SIGN}))?$")
# Codes such as 007 and numbers longer than a value holds exactly stay text.
DIGITS = {
    ".": re.compile(r"(?:[1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d{0,14})(?:\.\d+)?"),
    ",": re.compile(r"(?:[1-9]\d{0,2}(?:\.\d{3})+|0|[1-9]\d{0,14})(?:,\d+)?"),
}
NUMBERS = re.compile(r"(?<![\w.,])\d[\d.,]*\d(?!\w)")
# Two letters in a row make a word.
WORD = re.compile(r"[^\W\d_]{2}")


def numberless(text: str) -> bool:
    """Whether a text writes no number, whatever signs, letters or words it prints instead."""
    return not any(char.isdigit() for char in text)


def core(text: str) -> tuple[str, bool]:
    """A written number without its signs and currency, and whether it is negative."""
    text = text.strip()
    negative = text.startswith(("-", "−")) or (text.startswith("(") and text.endswith(")"))
    text = text.strip("()").lstrip("+-−").rstrip("%").strip()
    found = CURRENCY.match(text)
    digits = (found["core"] if found else text).replace(" ", "").lstrip("-−")
    return digits, negative


def _read(digits: str, mark: str) -> float | None:
    if not DIGITS[mark].fullmatch(digits):
        return None
    return float(digits.replace("," if mark == "." else ".", "").replace(mark, "."))


def number(text: str, mark: str) -> float | None:
    """The value a text writes with this decimal mark, or None for a text it can't be."""
    digits, negative = core(text)
    value = _read(digits, mark)
    return -value if value is not None and negative else value


def _proofs(numbers: Iterable[str]) -> tuple[set[str], set[str]]:
    """The marks that some number allows alone, and the numbers that read differently with each."""
    proven, open_ = set(), set()
    for digits in numbers:
        readings = {mark: _read(digits, mark) for mark in DIGITS}
        possible = [mark for mark, value in readings.items() if value is not None]
        if len(possible) == 1:
            proven.add(possible[0])
        elif possible and readings["."] != readings[","]:
            open_.add(digits)
    return proven, open_


def decimal_mark(texts: Iterable[str], around: str = "") -> str | None:
    """The decimal mark of numbers written together, or None when they disagree or leave it open."""
    proven, open_ = _proofs(core(text)[0] for text in texts)
    if not proven and open_:
        # Nearby text counts only where it groups thousands, since times and sections use dots too.
        proven = _proofs(n for n in NUMBERS.findall(around) if n.count(".") + n.count(",") > 1)[0]
    if not proven:
        # 1,250 and 1.250 each read one way in English and the other in Indonesian, so stay text.
        return None if open_ else "."
    return proven.pop() if len(proven) == 1 else None


def indonesian(text: str) -> bool:
    """Whether a text's numbers prove the decimal comma, which answers write the English way."""
    numbers = [n for n in NUMBERS.findall(text) if "." in n or "," in n]
    return bool(numbers) and decimal_mark(numbers) == ","


def in_english(text: str, value: float) -> str:
    """A value's displayed text in English notation, told from Indonesian by the value itself."""
    readings = {mark: number(text, mark) for mark in DIGITS}
    distance = {m: abs(r - value) for m, r in readings.items() if r is not None}
    # A text that is more than a number, as 2.5M is, has the English notation of number formats.
    stands = min(distance, key=distance.__getitem__) if distance else "."
    return text if stands == "." else text.translate(SWAP)


def spelled(value: float, places: int | None = None) -> str:
    """A value in English notation at the given decimals, grouped from five digits."""
    shown = "" if places is None else f".{places}f"
    return format(value, ("," if abs(value) >= 10_000 else "") + shown)
