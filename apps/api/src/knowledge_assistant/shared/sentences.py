"""Text split into its sentences."""

import re

SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9(“\"])")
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
