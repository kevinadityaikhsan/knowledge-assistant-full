"""Policy matrices whose cells are clauses the server finds under their headings in the passages."""

import json
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.knowledge.identity import squash
from knowledge_assistant.visualizations.figures import MAX_FIGURE_BYTES, FigureRefused

MATRIX_TOOL_NAME = "showPolicyMatrix"
MAX_ROWS = 8
MAX_COLUMNS = 4
LABEL_CHARS = 120
QUOTE_CHARS = 400
MIN_QUOTE_WORDS = 3
UNVERIFIED = "Not verified from the selected passages"
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
BREAK = re.compile(r"<br\s*/?>", re.I)
# A table cell's points are separated by blank lines, written as two or more breaks.
POINTS = re.compile(r"(?:\s*<br\s*/?>\s*){2,}", re.I)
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
NUMBER = re.compile(r"\d+(?:[.,]\d+)*")

MATRIX_GUIDANCE = """## Policy matrix
showPolicyMatrix compares what documents state for two or more actors, groups or cases in a grid
of clauses. Use it rather than an interface when the question compares duties, rules or
conditions side by side. For each cell give the passage number, the shortest exact quotation that
states the point, and the heading it sits under: for a table, its cell's column header, written
as "row header · column header" when the table has several rows with headers; for prose, the
section heading above it. The server shows the whole sentence around each
quotation, and a cell it cannot find under that heading reads as not verified, so state the
takeaway in prose before the call. It is not for procedures with branching steps, numbers to
chart, or points the passages do not state."""


class Clause(BaseModel):
    """One cell's evidence: a quotation the server looks for under its heading in one passage."""

    model_config = ConfigDict(extra="forbid")
    row: int = Field(ge=1, le=MAX_ROWS, description="The cell's row, counting from 1.")
    column: int = Field(ge=1, le=MAX_COLUMNS, description="The cell's column, counting from 1.")
    source: int = Field(ge=1, description="The number of the passage the quotation is from.")
    quote: str = Field(
        min_length=1,
        max_length=QUOTE_CHARS,
        description="The shortest exact quotation from that passage that states the cell's point.",
    )
    heading: str = Field(
        min_length=1,
        max_length=300,
        description=(
            "The heading the quotation sits under: for a table, its cell's column header, as "
            "'row header · column header' when the table has several rows with headers; for "
            "prose, the section heading above it."
        ),
    )


class MatrixCall(BaseModel):
    """The matrix's labels and the clauses that fill its cells."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=200, description="What the matrix compares.")
    rows: list[str] = Field(
        min_length=1, max_length=MAX_ROWS, description="Row labels, such as the actors compared."
    )
    columns: list[str] = Field(
        min_length=1,
        max_length=MAX_COLUMNS,
        description="Column labels, such as the groups or cases compared.",
    )
    cells: list[Clause] = Field(min_length=1, max_length=MAX_ROWS * MAX_COLUMNS)


MATRIX_TOOL = {
    "name": MATRIX_TOOL_NAME,
    "description": (
        "Compare what the passages state for actors, groups or cases in a grid of quoted clauses. "
        "Not for branching procedures, numbers to chart or points the passages do not state."
    ),
    "parameters": MatrixCall.model_json_schema(),
}


class Cell(BaseModel):
    clause: str | None = None
    heading: str | None = None
    section: str | None = None
    source: int | None = None
    page: int | None = None


class MatrixContent(BaseModel):
    """A policy matrix as saved and drawn, holding only clauses found in their passages."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["matrix"] = "matrix"
    status: Literal["ready"] = "ready"
    title: str
    rows: list[str]
    columns: list[str]
    cells: list[list[Cell]]
    # The passages the verified clauses come from, which the answer cites.
    sources: list[int]
    # Each cited passage's document, so an exported matrix names where its clauses come from.
    documents: dict[str, str]
    caveats: list[str]


def _cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def _table_rows(lines: list[str], index: int) -> tuple[list[str], list[list[str]], int] | None:
    """The header and rows of a pipe table starting at a line, and the line after it, or None."""
    if "|" not in lines[index] or index + 1 >= len(lines) or not SEPARATOR.match(lines[index + 1]):
        return None
    header, rows, index = _cells(lines[index]), [], index + 2
    while index < len(lines) and "|" in lines[index]:
        rows.append(_cells(lines[index]))
        index += 1
    return header, rows, index


def _table_blocks(header: list[str], rows: list[list[str]]) -> list[tuple[list[str], str, bool]]:
    """Each cell with the headers its heading must name, the row header too in a many-row table."""
    blocks = []
    for row in rows:
        for at, cell in enumerate(row):
            column = header[at] if at < len(header) else ""
            # Several rows share a column header, so only the row header tells their cells apart.
            named = [row[0], column] if len(rows) > 1 and at and row[0] else [column]
            blocks.append(([name for name in named if name], cell, True))
    return blocks


def _blocks(passage: str, section: str | None) -> list[tuple[list[str], str, bool]]:
    """Each table cell with the headers it sits under, and each paragraph with its heading."""
    blocks: list[tuple[list[str], str, bool]] = []
    lines = passage.splitlines()
    heading, paragraph, index = section, [], 0

    def close() -> None:
        if paragraph:
            blocks.append(([heading] if heading else [], " ".join(paragraph), False))
            paragraph.clear()

    while index < len(lines):
        if table := _table_rows(lines, index):
            close()
            blocks += _table_blocks(table[0], table[1])
            index = table[2]
            continue
        line = lines[index]
        if found := HEADING.match(line):
            close()
            heading = found[1]
        elif line.strip():
            paragraph.append(line.strip())
        else:
            close()
        index += 1
    close()
    return blocks


def _sentences(text: str) -> list[str]:
    """The text's sentences, not split after an abbreviation such as e.g."""
    found: list[str] = []
    for piece in SENTENCE.split(text):
        if found and found[-1].split()[-1].lower().lstrip('("“') in ABBREVIATIONS:
            found[-1] += " " + piece
        else:
            found.append(piece)
    return found


def _sentence(block: str, quote: str, table: bool) -> str:
    """A table cell's point, or a paragraph's sentence, that holds the quotation."""
    for point in POINTS.split(block):
        text = " ".join(BREAK.sub(" ", point).split())
        if quote in squash(text):
            # A cell's point keeps the exceptions written after it, and prose its own sentence.
            if table:
                return text
            return next((unit for unit in _sentences(text) if quote in squash(unit)), text)
    return " ".join(BREAK.sub(" ", block).split())


def _same(a: str, b: str) -> bool:
    return squash(a).rstrip(":").strip() == squash(b).rstrip(":").strip()


def _names(heading: str, named: list[str]) -> bool:
    """Whether a heading names a cell's one header, or each of its row and column headers."""
    if len(named) == 1:
        return _same(heading, named[0])
    given = squash(heading)
    words = [squash(name).rstrip(":").strip() for name in named]
    return bool(words) and all(
        re.search(rf"(?<!\w){re.escape(word)}(?!\w)", given) for word in words
    )


def _verify(clause: Clause, sources: list[dict]) -> Cell | None:
    """The clause as its passage states it, when the quotation sits under its heading there."""
    quote = squash(clause.quote)
    if len(quote.split()) < MIN_QUOTE_WORDS or clause.source > len(sources):
        return None
    source = sources[clause.source - 1]
    if source.get("worksheet") or not source.get("text"):
        return None
    for named, block, table in _blocks(source["text"], source.get("section")):
        if quote in squash(BREAK.sub(" ", block)) and _names(clause.heading, named):
            return Cell(
                clause=_sentence(block, quote, table),
                heading=clause.heading.strip().rstrip(":").strip(),
                section=source.get("section"),
                source=clause.source,
                page=source.get("page_start"),
            )
    return None


def _labels(call: MatrixCall) -> None:
    """Refuses an empty title or label, and two rows or two columns under one label."""
    for labels in (call.rows, call.columns):
        names = [label.strip().casefold() for label in labels]
        if not all(names) or len(set(names)) != len(names):
            raise FigureRefused("Each row and column needs its own label.")
    if not call.title.strip():
        raise FigureRefused("The matrix needs a title.")


def _check_numbers(label: str, clauses: list[str]) -> None:
    stated = {number for clause in clauses for number in NUMBER.findall(clause)}
    extra = [number for number in NUMBER.findall(label) if number not in stated]
    if extra:
        raise FigureRefused(f"A label states {extra[0]}, which its clauses do not.")


def materialize(arguments: dict, sources: list[dict]) -> dict:
    """The matrix's content with each cell verified or marked, or FigureRefused when none holds."""
    try:
        call = MatrixCall.model_validate(arguments)
    except ValidationError:
        raise FigureRefused("The matrix request was incomplete.") from None
    _labels(call)
    places = [(clause.row, clause.column) for clause in call.cells]
    if len(set(places)) != len(places):
        raise FigureRefused("Each cell holds one clause.")
    if any(row > len(call.rows) or column > len(call.columns) for row, column in places):
        raise FigureRefused("A clause names a cell outside the matrix.")
    grid = [[Cell() for _ in call.columns] for _ in call.rows]
    for clause in call.cells:
        grid[clause.row - 1][clause.column - 1] = _verify(clause, sources) or Cell()
    clauses = [cell.clause for row in grid for cell in row if cell.clause]
    if not clauses:
        raise FigureRefused("None of the clauses could be found in the selected passages.")
    for at, label in enumerate(call.rows):
        _check_numbers(label, [cell.clause for cell in grid[at] if cell.clause])
    for at, label in enumerate(call.columns):
        _check_numbers(label, [row[at].clause for row in grid if row[at].clause])
    _check_numbers(call.title, clauses)
    missing = sum(cell.clause is None for row in grid for cell in row)
    content = MatrixContent(
        title=call.title.strip(),
        rows=[label.strip()[:LABEL_CHARS] for label in call.rows],
        columns=[label.strip()[:LABEL_CHARS] for label in call.columns],
        cells=grid,
        sources=(cited := sorted({cell.source for row in grid for cell in row if cell.source})),
        documents={str(n): sources[n - 1].get("filename", "") for n in cited},
        caveats=[f"{missing} of {len(call.rows) * len(call.columns)} cells: {UNVERIFIED.lower()}."]
        if missing
        else [],
    ).model_dump()
    if len(json.dumps(content, ensure_ascii=False)) > MAX_FIGURE_BYTES:
        raise FigureRefused("The matrix is too large to draw.")
    return content
