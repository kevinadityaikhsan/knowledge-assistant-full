"""The numbers an answer states that its evidence lacks, which the answer's trace records."""

import re

from knowledge_assistant.tables.queries import READ_ROWS
from knowledge_assistant.visualizations import datasets, surfaces

# Text an answer writes beside its claims: citation markers and the numbers of a list's items.
MARKUP = re.compile(r"\[\d+\]|^\s*\d+[.)]\s", re.MULTILINE)


def allowed(evidence: str, results: dict[str, dict]) -> set[str]:
    """The numbers the answer's model was given, in its context and its query results."""
    queries = {
        key: datasets.prepared({**found, "rows": found["rows"][:READ_ROWS]})
        for key, found in results.items()
    }
    return surfaces.allowed_numbers(datasets.with_turns(queries), [evidence])


def unsupported(text: str, numbers: set[str]) -> list[str]:
    """The numbers a text states that the evidence lacks."""
    # Words state a fall without its minus sign, as in "down 2.4" for -2.4.
    stated = numbers | {number.removeprefix("-") for number in numbers}
    return sorted(surfaces.numbers_in(MARKUP.sub("", text)) - stated)
