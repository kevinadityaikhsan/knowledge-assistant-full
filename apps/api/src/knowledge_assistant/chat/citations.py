"""Citation markers [n] in answers, matched to the numbered sources."""

import re

from knowledge_assistant.documents.citations import citation

MARKER = re.compile(r"\[(\d+)\]")


def cited_numbers(answer: str) -> list[int]:
    """Source numbers in order of first appearance."""
    return list(dict.fromkeys(int(n) for n in MARKER.findall(answer)))


def drop_invalid_markers(answer: str, source_count: int) -> str:
    return MARKER.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= source_count else "", answer)


def build_citations(answer: str, sources: list[dict]) -> list[dict]:
    return [citation(n, sources[n - 1]) for n in cited_numbers(answer) if 1 <= n <= len(sources)]
