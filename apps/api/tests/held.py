"""Chunks with the statements the split stage holds, each block cut after its sentences."""

import json
import re

from knowledge_assistant.indexing.statements import blocks, cell_statements


def held(text: str) -> list[dict]:
    """A passage's statements as the split stage holds them, cut after each sentence's end."""
    found = []
    cells = cell_statements(text)
    for n, block in enumerate(blocks(text)):
        if n in cells:
            found += cells[n]
            continue
        parts = (
            [block["text"]]
            if block["kind"] == "row"
            else re.split(r"(?<=[.?!:])\s+", block["text"])
        )
        # These test passages print a lead-in with a colon, which stands in for the model's reading.
        found += [
            {"kind": block["kind"], "label": "", "text": p, "block": n, "leads": p.endswith(":")}
            for p in parts
        ]
    return found


def with_statements(chunks: list[dict]) -> list[dict]:
    return [{**chunk, "statements": json.dumps(held(chunk["text"]))} for chunk in chunks]
