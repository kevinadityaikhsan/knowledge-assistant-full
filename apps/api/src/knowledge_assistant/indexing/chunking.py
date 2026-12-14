"""Chunks within each page, so every chunk cites exactly one page."""

import re

from langchain_text_splitters import RecursiveCharacterTextSplitter

# Characters past which a page is cut, as each part of a cut table can state a merged cell again.
CHUNK_SIZE = 8000
SEPARATORS = ["\n# ", "\n## ", "\n### ", "\n\n", "\n", ". ", " ", ""]
HEADING = re.compile(r"^#{1,6}\s+(.+)$", re.MULTILINE)
TABLE = re.compile(
    r"^(?P<header>[^\n|]*\|[^\n]*\n"
    r"[ \t]*\|?[ \t]*:?-{3,}:?[ \t]*(?:\|[ \t]*:?-{3,}:?[ \t]*)+\|?[ \t]*\n)"
    r"(?P<rows>(?:[^\n|]*\|[^\n]*(?:\n|$))+)",
    re.MULTILINE,
)

_splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    # Extraction reads each chunk with the one before it, so the cuts repeat no text.
    chunk_overlap=0,
    separators=SEPARATORS,
    add_start_index=True,
)


def _section(
    headings: list[tuple[int, str]], start: int, end: int, above: str | None
) -> str | None:
    """The heading over most of the text from `start` to `end`, the first one on a tie."""
    parts = [(0, above), *headings]
    ends = [position for position, _ in headings] + [end]
    lengths = [
        min(stop, end) - max(first, start) for (first, _), stop in zip(parts, ends, strict=True)
    ]
    return parts[lengths.index(max(lengths))][1]


def chunk_pages(pages: list[str]) -> list[dict]:
    """Returns [{"text", "page_start", "page_end", "section"}] with 1-based page numbers."""
    chunks = []
    section = None
    for number, page in enumerate(pages, start=1):
        headings = [(m.start(), m.group(1).strip()) for m in HEADING.finditer(page)]
        tables = list(TABLE.finditer(page))
        for piece in _splitter.create_documents([page]):
            text = piece.page_content
            start = piece.metadata["start_index"]
            lead = start + len(text) - len(text.lstrip())
            header = next((m["header"] for m in tables if m.start("rows") <= lead < m.end()), "")
            chunks.append(
                {
                    "text": (header + text).strip(),
                    "page_start": number,
                    "page_end": number,
                    "section": _section(headings, lead, start + len(text), section),
                }
            )
        if headings:
            section = headings[-1][1]
    return [chunk for chunk in chunks if chunk["text"]]
