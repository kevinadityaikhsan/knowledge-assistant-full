"""Chunks within each page, so every chunk cites exactly one page; long pages split with overlap."""

import re
from bisect import bisect_right

from langchain_text_splitters import RecursiveCharacterTextSplitter

CHUNK_SIZE = 3000
CHUNK_OVERLAP = 400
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
    chunk_overlap=CHUNK_OVERLAP,
    separators=SEPARATORS,
    add_start_index=True,
)


def chunk_pages(pages: list[str]) -> list[dict]:
    """Returns [{"text", "page_start", "page_end", "section"}] with 1-based page numbers."""
    chunks = []
    section = None
    for number, page in enumerate(pages, start=1):
        headings = [(m.start(), m.group(1).strip()) for m in HEADING.finditer(page)]
        heading_starts = [position for position, _ in headings]
        tables = list(TABLE.finditer(page))
        for piece in _splitter.create_documents([page]):
            text = piece.page_content
            # A heading that opens the chunk names it; otherwise the nearest heading above does,
            # which may sit on an earlier page.
            lead = piece.metadata["start_index"] + len(text) - len(text.lstrip())
            index = bisect_right(heading_starts, lead) - 1
            header = next((m["header"] for m in tables if m.start("rows") <= lead < m.end()), "")
            chunks.append(
                {
                    "text": (header + text).strip(),
                    "page_start": number,
                    "page_end": number,
                    "section": headings[index][1] if index >= 0 else section,
                }
            )
        if headings:
            section = headings[-1][1]
    return [chunk for chunk in chunks if chunk["text"]]
