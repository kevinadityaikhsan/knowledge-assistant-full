"""Numbers as a sheet displays them, and readable ones where no format says how."""

import re
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

# Group and decimal separators of the locales a format code may name, by Windows locale ID.
SEPARATORS = {
    0x0407: (".", ","),
    0x040C: (" ", ","),
    0x0410: (".", ","),
    0x0413: (".", ","),
    0x0416: (".", ","),
    0x0421: (".", ","),
    0x0C0A: (".", ","),
}
INVARIANT = (",", ".")
# People write up to four decimals, as in a rate of 1.0832, so a longer number is a calculation.
WRITTEN_PLACES = 4
TOKEN = re.compile(r'"[^"]*"|\\.|_.|\*.|\[[^\]]*\]|.', re.S)
PLACEHOLDERS = set("0#?")
LOCALE = re.compile(r"\[\$([^-\]]*)(?:-([0-9A-Fa-f]+))?\]")
COLOR = re.compile(r"\[(?:black|blue|cyan|green|magenta|red|white|yellow|color\s*\d+)\]", re.I)


def decimals(value: float | Decimal) -> int:
    """The decimals a value is written with, without the noise of binary arithmetic."""
    return max(0, -int(Decimal(f"{value:.12g}").normalize().as_tuple().exponent))


def places(value: float | Decimal) -> int:
    """The decimals of a number without a format: as written, or three digits of a calculation."""
    written = decimals(value)
    return written if written <= WRITTEN_PLACES else max(1, 2 - Decimal(str(value)).adjusted())


def apart(values: list[tuple[float, int]]) -> int:
    """The fewest decimals to add to values at their places, so those that differ show apart."""
    most = max((decimals(value) - places for value, places in values), default=0)
    for more in range(max(most, 0)):
        shown: dict[float, float] = {}
        if all(shown.setdefault(round(v, p + more), v) == v for v, p in values):
            return more
    return max(most, 0)


def shown_places(code: str) -> int | None:
    """The decimals a number format shows, or None when it leaves them to the value."""
    section = _parse(_split(code)[0])
    return len(section.digits.rstrip(",").partition(".")[2]) if section and section.digits else None


@dataclass
class Section:
    """One section of a format code: the literals around one run of digit placeholders."""

    before: list[str] = field(default_factory=list)
    digits: str = ""
    after: list[str] = field(default_factory=list)
    percent: int = 0
    separators: tuple[str, str] = INVARIANT


def _split(code: str) -> list[str]:
    """The code's sections, split at semicolons outside quotes and brackets."""
    sections, current = [], ""
    for token in TOKEN.findall(code):
        if token == ";":
            sections.append(current)
            current = ""
        else:
            current += token
    return [*sections, current]


def _token(token: str, section: Section) -> str | None:
    """A token's literal text, recording locales and percents on the section, or None if unknown."""
    if token.startswith('"'):
        return token[1:-1]
    if token.startswith("\\"):
        return token[1:]
    if token.startswith("_"):
        return ""
    if token.startswith("*"):
        return " " if token[1:] == " " else ""
    if token.startswith("["):
        if locale := LOCALE.fullmatch(token):
            if locale[2]:
                # The upper bits of a locale ID choose its calendar and numerals.
                section.separators = SEPARATORS.get(int(locale[2], 16) & 0xFFFF, INVARIANT)
            return locale[1]
        return "" if COLOR.fullmatch(token) else None
    if token == "%":
        section.percent += 1
        return "%"
    if token.isalpha() or token == "@":
        return None
    return token


def _parse(text: str) -> Section | None:
    """The section's literals and its one digit run, or None when it has another shape."""
    section = Section()
    for token in TOKEN.findall(text):
        if token in PLACEHOLDERS or (section.digits and not section.after and token in ",."):
            if section.after or (token == "." and "." in section.digits):
                return None
            section.digits += token
            continue
        literal = _token(token, section)
        if literal is None:
            return None
        (section.after if section.digits else section.before).append(literal)
    return section


def _number(amount: Decimal, digits: str) -> str:
    """The amount laid out by a run of digit placeholders, with invariant separators."""
    scale = len(digits) - len(digits.rstrip(","))
    pattern = digits.rstrip(",")
    whole, _, fraction = pattern.partition(".")
    amount = amount / Decimal(1000) ** scale
    places = len(fraction)
    least = fraction.count("0")
    rounded = amount.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    integer, _, decimals = format(rounded, f".{places}f").partition(".")
    decimals = decimals.rstrip("0").ljust(least, "0")
    minimum = whole.count("0")
    integer = integer.zfill(minimum)
    if minimum == 0 and integer == "0":
        integer = ""
    if "," in whole and integer:
        head = len(integer) % 3 or 3
        integer = ",".join([integer[:head], *re.findall("...", integer[head:])])
    return integer + ("." + decimals if decimals else "")


def scaled(value: int | float | Decimal, code: str) -> int | float | Decimal:
    """The value on the scale its format shows, as 0.16 in percent is 16 and 1500000 is 1.5."""
    section = _parse(_split(code)[0])
    if section is None:
        return value
    # A letter after the number, as in 1.5M, states the scale that the value then keeps.
    named = any(text.isalpha() for text in section.after)
    thousands = 0 if named else len(section.digits) - len(section.digits.rstrip(","))
    if not section.percent and not thousands:
        return value
    factor = Decimal(100) ** section.percent / Decimal(1000) ** thousands
    return float(Decimal(str(value)) * factor)


def render(value: int | float | Decimal, code: str) -> str | None:
    """The value as the format code displays it, or None for a code these rules don't cover."""
    if code.strip().lower() in {"general", "@", ""}:
        return str(round(value, places(value)))
    sections = _split(code)
    if len(sections) > 4:
        return None
    try:
        amount = Decimal(str(value))
    except InvalidOperation:
        return None
    sign = ""
    if amount < 0 and len(sections) > 1:
        text, amount = sections[1], -amount
    elif amount == 0 and len(sections) > 2:
        text = sections[2]
    else:
        text, sign, amount = sections[0], "-" if amount < 0 else "", abs(amount)
    section = _parse(text)
    if section is None:
        return None
    number = ""
    if section.digits:
        number = _number(amount * Decimal(100) ** section.percent, section.digits)
        group, point = section.separators
        number = number.translate({ord(","): "\0", ord("."): point}).replace("\0", group)
    return (sign + "".join(section.before) + number + "".join(section.after)).strip()
