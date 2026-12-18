"""Chunks with the statements the split stage holds, each block cut after its sentences."""

import json
import re

from knowledge_assistant.indexing.statements import blocks


def held(text: str) -> list[dict]:
    """A passage's statements as the split stage holds them, cut after each sentence's end."""
    found = []
    for n, block in enumerate(blocks(text)):
        whole = block["kind"] in ("row", "line")
        parts = [block["text"]] if whole else re.split(r"(?<=[.?!:])\s+", block["text"])
        for i, part in enumerate(parts):
            label = block["label"] if i == 0 else ""
            found.append({"kind": block["kind"], "label": label, "text": part, "block": n})
    return found


def with_statements(chunks: list[dict]) -> list[dict]:
    return [{**chunk, "statements": json.dumps(held(chunk["text"]))} for chunk in chunks]
