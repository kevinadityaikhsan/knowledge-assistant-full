"""Citation markers [n] in answers, matched to the numbered sources."""

import re

from knowledge_assistant.tables.cited_cells import sheet_fields

MARKER = re.compile(r"\[(\d+)\]")
SNIPPET_CHARS = 200


def cited_numbers(answer: str) -> list[int]:
    """Source numbers in order of first appearance."""
    return list(dict.fromkeys(int(n) for n in MARKER.findall(answer)))


def drop_invalid_markers(answer: str, source_count: int) -> str:
    return MARKER.sub(lambda m: m.group(0) if 1 <= int(m.group(1)) <= source_count else "", answer)


def build_citations(answer: str, sources: list[dict]) -> list[dict]:
    citations = []
    for n in cited_numbers(answer):
        if 1 <= n <= len(sources):
            source = sources[n - 1]
            citations.append(
                {
                    "n": n,
                    "document_id": source["document_id"],
                    "filename": source["filename"],
                    "page_start": source["page_start"],
                    "page_end": source["page_end"],
                    "chunk_id": source["chunk_id"],
                    "snippet": " ".join(source["text"].split())[:SNIPPET_CHARS],
                    **sheet_fields(source),
                }
            )
    return citations
