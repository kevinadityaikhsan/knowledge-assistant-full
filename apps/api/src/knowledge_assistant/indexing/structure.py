"""A transcribed document's page furniture, section tree and the passages cut in each section."""

import re
from collections import Counter
from dataclasses import dataclass, field

from knowledge_assistant.knowledge.identity import unmarked

PASSAGE_CHARS = 1800
# A first or last line or paragraph repeated on this many pages, digits aside, is page furniture.
FURNITURE_PAGES = 3
# Page furniture is short, so a longer edge paragraph is content even when it repeats.
FURNITURE_CHARS = 160

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*$")
PAGE_NUMBER = re.compile(r"^(?:page\s+)?\d{1,4}(?:\s+of\s+\d{1,4})?$", re.IGNORECASE)
PAGE_SUFFIX = re.compile(r"\s*\bpage\s+\d{1,4}\s+of\s+\d{1,4}\W*$", re.IGNORECASE)
RULE = re.compile(r"^-{3,}$")
FOOTNOTE = re.compile(r"^(?:\d{1,3}|[*†‡])\s+\S")
# Text that ends a sentence, a list item, a table row or a formula.
CLOSED = re.compile(r"[.!?:;)\]|’”\"']\s*$")


@dataclass
class Block:
    text: str
    kind: str  # heading, text, table or footnote
    level: int = 0
    # Where each page begins in the text, as (offset, page) pairs.
    pages: list[tuple[int, int]] = field(default_factory=list)

    @property
    def page_start(self) -> int:
        return self.pages[0][1]

    @property
    def page_end(self) -> int:
        return self.pages[-1][1]


@dataclass
class Section:
    path: list[str]
    level: int
    order: int
    blocks: list[Block] = field(default_factory=list)

    @property
    def page_start(self) -> int:
        return min(block.page_start for block in self.blocks)

    @property
    def page_end(self) -> int:
        return max(block.page_end for block in self.blocks)


def _key(lines: list[str]) -> str:
    """Text compared across pages: no page number, markup, punctuation, spacing, case or digits."""
    text = PAGE_SUFFIX.sub("", unmarked(" ".join(lines)))
    return re.sub(r"\W|_", "", re.sub(r"\d+", "0", text.casefold()))


def _edges(lines: list[str]) -> list[list[list[int]]]:
    """Short furniture candidates at the top and at the bottom: the edge paragraph and edge line."""
    filled = [n for n, line in enumerate(lines) if line.strip()]
    if not filled:
        return []
    top, bottom = [filled[0]], [filled[-1]]
    while top[-1] + 1 < len(lines) and lines[top[-1] + 1].strip():
        top.append(top[-1] + 1)
    while bottom[0] > 0 and lines[bottom[0] - 1].strip():
        bottom.insert(0, bottom[0] - 1)
    return [
        [u for u in (block, [edge]) if len(" ".join(lines[n] for n in u)) <= FURNITURE_CHARS]
        for block, edge in ((top, filled[0]), (bottom, filled[-1]))
    ]


def furniture(pages: list[str]) -> set[str]:
    """Keys of the edge paragraphs and lines that repeat on several pages."""
    seen: Counter[str] = Counter()
    for page in pages:
        lines = page.splitlines()
        seen.update({_key([lines[n] for n in u]) for units in _edges(lines) for u in units})
    return {key for key, count in seen.items() if key and count >= FURNITURE_PAGES}


def _content(text: str, repeated: set[str]) -> list[str]:
    """A page's lines without its furniture: repeated edges and a closing page number."""
    lines = [line.rstrip() for line in text.splitlines()]
    removed: set[int] = set()
    for units in _edges(lines):
        unit = next((u for u in units if _key([lines[n] for n in u]) in repeated), [])
        removed.update(unit)
    kept = [n for n, line in enumerate(lines) if n not in removed and line.strip()]
    if kept:
        last = kept[-1]
        if PAGE_NUMBER.match(unmarked(lines[last])):
            removed.add(last)
        else:
            lines[last] = PAGE_SUFFIX.sub("", lines[last])
    return [line for n, line in enumerate(lines) if n not in removed]


def bodies(pages: list[str]) -> list[str]:
    """Each page's text without its furniture."""
    repeated = furniture(pages)
    return ["\n".join(_content(text, repeated)) for text in pages]


def _groups(lines: list[str]) -> list[tuple[list[str], bool]]:
    """Runs of lines split at blank lines, headings and table edges, each marked if after a rule."""
    groups: list[tuple[list[str], bool]] = []
    current: list[str] = []
    after_rule = False

    def close() -> None:
        if current:
            groups.append((list(current), after_rule))
            current.clear()

    for line in lines:
        stripped = line.strip()
        is_table = stripped.startswith("|")
        if RULE.match(stripped):
            close()
            after_rule = True
        elif not stripped:
            close()
        elif HEADING.match(stripped) and not is_table:
            close()
            groups.append(([stripped], after_rule))
        else:
            if current and is_table != current[-1].strip().startswith("|"):
                close()
            current.append(line)
    close()
    return groups


def _block(lines: list[str], after_rule: bool, number: int) -> Block:
    body = "\n".join(lines).strip()
    if body.startswith("|"):
        return Block(body, "table", 0, [(0, number)])
    heading = HEADING.match(body)
    if heading:
        return Block(heading.group(2).strip(), "heading", len(heading.group(1)), [(0, number)])
    kind = "footnote" if after_rule and FOOTNOTE.match(body) else "text"
    return Block(body, kind, 0, [(0, number)])


def _divider(row: str) -> bool:
    return set(row.strip()) <= set("|-: ") and "-" in row


def _has_header(rows: list[str]) -> bool:
    return len(rows) > 1 and _divider(rows[1])


def _columns(table: str) -> int:
    return table.splitlines()[0].strip().strip("|").count("|") + 1


def _continues(previous: Block, following: Block) -> bool:
    """Whether the first block of a page carries on the last block of the page before."""
    if previous.kind == "text" and following.kind == "text":
        # A cut sentence leaves its clause open and resumes in lower case.
        return not CLOSED.search(previous.text) and following.text[:1].islower()
    if previous.kind == "table" and following.kind == "table":
        rows, head = following.text.splitlines(), previous.text.splitlines()[0]
        # Continued rows come with no header of their own, or with the same header repeated.
        same_columns = _columns(previous.text) == _columns(following.text)
        return same_columns and (not _has_header(rows) or rows[0] == head)
    return False


def _join(previous: Block, following: Block) -> None:
    if previous.kind == "table":
        rows = following.text.splitlines()
        joiner, addition = "\n", "\n".join(rows[2:] if _has_header(rows) else rows)
    else:
        joiner, addition = " ", following.text
    offset = len(previous.text) + len(joiner)
    previous.text += joiner + addition
    previous.pages.append((offset, following.page_start))


def blocks(texts: list[str]) -> list[Block]:
    """The blocks of page texts without furniture, in reading order, with cut clauses joined."""
    result: list[Block] = []
    for number, text in enumerate(texts, start=1):
        page = [_block(lines, rule, number) for lines, rule in _groups(text.splitlines())]
        body = [block for block in page if block.kind != "footnote"]
        notes = [block for block in page if block.kind == "footnote"]
        last = next((b for b in reversed(result) if b.kind != "footnote"), None)
        if last is not None and body and _continues(last, body[0]):
            _join(last, body.pop(0))
            # The earlier page's notes follow the joined block rather than splitting it.
            moved = [b for b in result[result.index(last) + 1 :] if b.kind == "footnote"]
            result = [b for b in result if b not in moved] + moved
        result += body + notes
    return result


def sections(found: list[Block]) -> list[Section]:
    """Sections in reading order with heading paths, and text before the first heading in one."""
    result: list[Section] = []
    path: list[tuple[int, str]] = []
    current = Section([], 0, 0)
    for block in found:
        if block.kind != "heading":
            current.blocks.append(block)
            continue
        while path and path[-1][0] >= block.level:
            path.pop()
        path.append((block.level, block.text))
        if current.blocks:
            result.append(current)
        current = Section([name for _, name in path], block.level, 0)
    if current.blocks:
        result.append(current)
    for order, section in enumerate(result):
        section.order = order
    return result


def _slice(block: Block, start: int, end: int) -> Block:
    """The text between two offsets, with the page it starts on and the pages beginning inside."""
    raw = block.text[start:end]
    begin = start + len(raw) - len(raw.lstrip())
    opening = [page for offset, page in block.pages if offset <= begin][-1]
    inside = [(offset - begin, page) for offset, page in block.pages if begin < offset < end]
    return Block(raw.strip(), block.kind, 0, [(0, opening), *inside])


def _group_labels(rows: list[str]) -> list[int]:
    """Rows that hold text in the first cell alone, above a row with more cells filled."""
    filled = [[bool(cell.strip()) for cell in row.strip().strip("|").split("|")] for row in rows]
    return [
        n
        for n, cells in enumerate(filled[:-1])
        if cells[0] and len(cells) > 1 and not any(cells[1:]) and any(filled[n + 1][1:])
    ]


def _table_parts(block: Block) -> list[Block]:
    """A table longer than a passage, split by rows, each part with its header and group label."""
    rows = block.text.splitlines()
    first = 2 if _has_header(rows) else 1
    header = "\n".join(rows[:first])
    labels = [n for n in _group_labels(rows) if n >= first]
    starts = [0]
    for row in rows:
        starts.append(starts[-1] + len(row) + 1)
    parts: list[Block] = []
    while first < len(rows):
        label = max((n for n in labels if n <= first), default=first)
        lead = header + (f"\n{rows[label]}" if label < first else "")
        end = first + (2 if first in labels else 1)
        while end < len(rows) and len(lead) + starts[end + 1] - starts[first] <= PASSAGE_CHARS:
            end += 1
        if end - 1 in labels:
            end -= 1
        body = _slice(block, starts[first], starts[end] - 1)
        pages = [(0, body.page_start)] + [(o + len(lead) + 1, page) for o, page in body.pages[1:]]
        parts.append(Block(f"{lead}\n{body.text}", "table", 0, pages))
        first = end
    return parts


def _sentences(block: Block) -> list[Block]:
    """A paragraph longer than a passage, split after sentence ends, each part keeping its page."""
    parts: list[Block] = []
    start = 0
    for match in re.finditer(r"(?<=[.!?])\s+", block.text):
        if match.start() - start >= PASSAGE_CHARS * 0.8:
            parts.append(_slice(block, start, match.start()))
            start = match.end()
    parts.append(_slice(block, start, len(block.text)))
    return parts


def _pieces(block: Block) -> list[Block]:
    if len(block.text) <= PASSAGE_CHARS:
        return [block]
    return _table_parts(block) if block.kind == "table" else _sentences(block)


def _passage(path: list[str], order: int, found: list[Block]) -> dict:
    text, offsets = "", []
    for block in found:
        base = len(text) + (2 if text else 0)
        text += ("\n\n" if text else "") + block.text
        offsets += [(base + offset, page) for offset, page in block.pages]
    pages = [page for _, page in offsets]
    # Only the points where the page changes are kept.
    offsets = [item for n, item in enumerate(offsets) if n == 0 or item[1] != offsets[n - 1][1]]
    return {
        "text": text,
        "page_start": min(pages),
        "page_end": max(pages),
        "page_offsets": [list(item) for item in offsets],
        "section": " › ".join(path),
        "path": path,
        "section_order": order,
        "kind": "table" if {block.kind for block in found} == {"table"} else "text",
    }


def _size(found: list[Block]) -> int:
    return sum(len(block.text) + 2 for block in found)


def _common(paths: list[list[str]]) -> list[str]:
    shared: list[str] = []
    for names in zip(*paths, strict=False):
        if len(set(names)) > 1:
            break
        shared.append(names[0])
    return shared


def _group(group: list[Section]) -> dict:
    """Consecutive sections of one parent in one passage, each heading kept in bold in its text."""
    if len(group) == 1:
        return _passage(group[0].path, group[0].order, group[0].blocks)
    found: list[Block] = []
    for section in group:
        heading = Block(f"**{section.path[-1]}**", "text", 0, [(0, section.page_start)])
        found += [heading, *section.blocks]
    return _passage(_common([s.path for s in group]), group[0].order, found)


def _split(section: Section) -> list[dict]:
    """A section in passages of up to PASSAGE_CHARS characters, cut at block boundaries."""
    result: list[dict] = []
    pending: list[Block] = []
    for block in [piece for b in section.blocks for piece in _pieces(b)]:
        if pending and _size(pending) + len(block.text) > PASSAGE_CHARS:
            result.append(_passage(section.path, section.order, pending))
            pending = []
        pending.append(block)
    if pending:
        result.append(_passage(section.path, section.order, pending))
    return result


def passages(found: list[Section]) -> list[dict]:
    """Passages that group small sibling sections and cut long ones, never crossing a parent."""
    result: list[dict] = []
    group: list[Section] = []
    for section in found:
        if group and _joins(group, section):
            group.append(section)
            continue
        if group:
            result.append(_group(group))
        # Text before the first heading belongs to no section, so it never shares a passage.
        group = [section] if section.path and _weight(section) <= PASSAGE_CHARS else []
        if not group:
            result += _split(section)
    if group:
        result.append(_group(group))
    return result


def _weight(section: Section) -> int:
    """A section's characters in a passage, with its heading as a grouped passage writes it."""
    return _size(section.blocks) + (len(section.path[-1]) + 6 if section.path else 0)


def _joins(group: list[Section], section: Section) -> bool:
    """The section is a small descendant of the group's parent that fits in the same passage."""
    parent = group[0].path[:-1]
    within = section.path[: len(parent)] == parent and len(section.path) > len(parent)
    return within and sum(map(_weight, [*group, section])) <= PASSAGE_CHARS


def document_passages(texts: list[str]) -> tuple[list[Section], list[dict]]:
    """The sections and passages of page texts whose furniture is removed and headings marked."""
    found = sections(blocks(texts))
    return found, passages(found)
