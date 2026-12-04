"""The CompareClauses call: a clause matrix whose every point is verified under its heading."""

import json
import re
from collections import Counter

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from knowledge_assistant.knowledge.identity import squash
from knowledge_assistant.tables.passages import HEADING, table_at
from knowledge_assistant.visualizations.models import FigureRefused

TOOL_NAME = "CompareClauses"

MAX_ROWS = 8
MAX_COLUMNS = 4
MAX_POINTS = 6
LABEL_CHARS = 120
QUOTE_CHARS = 400
MIN_QUOTE_WORDS = 3
UNVERIFIED = "Not verified from the selected passages"
BREAK = re.compile(r"<br\s*/?>", re.I)
# A table cell's points are separated by blank lines, written as two or more breaks, or by bullets.
POINTS = re.compile(r"(?:\s*<br\s*/?>\s*){2,}|\s*<br\s*/?>\s*(?=[•·])", re.I)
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


class Point(BaseModel):
    """One verified point: the passage's own text around a quotation, with where it sits."""

    text: str
    heading: str
    section: str | None = None
    source: int
    page: int | None = None


class Cell(BaseModel):
    # An empty cell has no point verified from the selected passages.
    points: list[Point] = []


def plain(text: str) -> str:
    """Normalize inline HTML breaks and whitespace for passage verification."""
    return " ".join(BREAK.sub(" ", text).split())


def _title(header: str) -> str:
    """A row header's first line, which names the row above any examples written under it."""
    return next((line for line in BREAK.split(header) if line.strip()), "")


def _table_blocks(header: list[str], rows: list[list[str]]) -> list[tuple[list[str], str, bool]]:
    """Each cell with the headers its heading must name, the row header too in a many-row table."""
    blocks, title = [], ""
    for row in rows:
        # A blank header continues the row above, as a cell spanning several rows is written.
        title = _title(row[0]) or title
        for at, cell in enumerate(row):
            column = header[at] if at < len(header) else ""
            # Several rows share a column header, so only the row header tells their cells apart.
            named = [title, column] if len(rows) > 1 and at else [column]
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
        if table := table_at(lines, index):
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
        text = plain(point)
        if quote in squash(text):
            # A cell's point keeps the exceptions written after it, and prose its own sentence.
            if table:
                return text.lstrip("•· ")
            return next((unit for unit in _sentences(text) if quote in squash(unit)), text)
    return plain(block)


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


def _verify(clause: Clause, sources: list[dict]) -> Point | None:
    """The clause as its passage states it, when the quotation sits under its heading there."""
    quote = squash(clause.quote)
    if len(quote.split()) < MIN_QUOTE_WORDS or clause.source > len(sources):
        return None
    source = sources[clause.source - 1]
    if source.get("worksheet") or not source.get("text"):
        return None
    for named, block, table in _blocks(source["text"], source.get("section")):
        if quote in squash(plain(block)) and _names(clause.heading, named):
            return Point(
                text=_sentence(block, quote, table),
                heading=clause.heading.strip().rstrip(":").strip(),
                section=source.get("section"),
                source=clause.source,
                page=source.get("page_start"),
            )
    return None


def _labels(title: str, rows: list[str], columns: list[str]) -> None:
    """Refuses an empty title or label, and two rows or two columns under one label."""
    for labels in (rows, columns):
        names = [label.strip().casefold() for label in labels]
        if not all(names) or len(set(names)) != len(names):
            raise FigureRefused("Each matrix row and column needs its own label.")
    if not title.strip():
        raise FigureRefused("The matrix needs a title.")


def _texts(cells: list[Cell]) -> list[str]:
    return [point.text for cell in cells for point in cell.points]


def _pieces(clause: Clause) -> list[Clause]:
    """The clause once per line of its quotation, so a quotation spanning points shows each one."""
    lines = [line.strip() for line in BREAK.split(clause.quote)]
    kept = [line for line in lines if len(line.split()) >= MIN_QUOTE_WORDS]
    return [clause.model_copy(update={"quote": line}) for line in kept] or [clause]


def _grid(
    rows: list[str], columns: list[str], clauses: list[Clause], sources: list[dict]
) -> tuple[list[list[Cell]], int]:
    """Each cell's verified points in call order, and the quotations left out of shown cells."""
    places = Counter((clause.row, clause.column) for clause in clauses)
    if max(places.values()) > MAX_POINTS:
        raise FigureRefused(f"A matrix cell holds at most {MAX_POINTS} points.")
    if any(row > len(rows) or column > len(columns) for row, column in places):
        raise FigureRefused("A clause names a cell outside the matrix.")
    grid = [[Cell() for _ in columns] for _ in rows]
    unverified: list[Cell] = []
    for clause in clauses:
        cell = grid[clause.row - 1][clause.column - 1]
        for piece in _pieces(clause):
            point = _verify(piece, sources)
            if point is None:
                unverified.append(cell)
            # Two quotations from one point of one passage show that point once.
            elif not any((p.text, p.source) == (point.text, point.source) for p in cell.points):
                if len(cell.points) >= MAX_POINTS:
                    raise FigureRefused(f"A matrix cell holds at most {MAX_POINTS} points.")
                cell.points.append(point)
    return grid, sum(bool(cell.points) for cell in unverified)


def _caveats(grid: list[list[Cell]], left_out: int) -> list[str]:
    missing = sum(not cell.points for row in grid for cell in row)
    caveats = []
    if missing:
        caveats.append(f"{missing} of {sum(map(len, grid))} cells: {UNVERIFIED.lower()}.")
    if left_out == 1:
        caveats.append("1 quotation was not found under its heading and is left out.")
    elif left_out:
        caveats.append(
            f"{left_out} quotations were not found under their headings and are left out."
        )
    return caveats


def _check_numbers(label: str, clauses: list[str]) -> None:
    stated = {number for clause in clauses for number in NUMBER.findall(clause)}
    extra = [number for number in NUMBER.findall(label) if number not in stated]
    if extra:
        raise FigureRefused(f"A matrix label states {extra[0]}, which its clauses do not.")


def build_matrix(
    title: str,
    rows: list[str],
    columns: list[str],
    clauses: list[Clause],
    sources: list[dict],
) -> tuple[dict, list[int], list[str]]:
    """Verify matrix clauses against passages and return block content, sources and caveats."""
    _labels(title, rows, columns)
    grid, left_out = _grid(rows, columns, clauses, sources)
    verified = _texts([cell for row in grid for cell in row])
    if not verified:
        raise FigureRefused("None of the clauses could be found under their headings.")
    for at, label in enumerate(rows):
        _check_numbers(label, _texts(grid[at]))
    for at, label in enumerate(columns):
        _check_numbers(label, _texts([row[at] for row in grid]))
    _check_numbers(title, verified)
    cited = sorted({point.source for row in grid for cell in row for point in cell.points})
    caveats = _caveats(grid, left_out)
    block = {
        "kind": "matrix",
        "title": title.strip(),
        "rows": [label.strip()[:LABEL_CHARS] for label in rows],
        "columns": [label.strip()[:LABEL_CHARS] for label in columns],
        "cells": [[cell.model_dump() for cell in row] for row in grid],
        "sources": cited,
        "caveats": caveats,
    }
    return block, cited, caveats


class CompareClauses(BaseModel):
    """Compare what the passages say across rows and columns, quoting each cell's points."""

    model_config = ConfigDict(extra="forbid")
    title: str = Field(min_length=1, max_length=140, description="What the matrix compares.")
    rows: list[str] = Field(min_length=1, max_length=MAX_ROWS)
    columns: list[str] = Field(min_length=1, max_length=MAX_COLUMNS)
    cells: list[Clause] = Field(min_length=1, max_length=MAX_ROWS * MAX_COLUMNS * MAX_POINTS)


TOOL = {
    "name": TOOL_NAME,
    "description": CompareClauses.__doc__,
    "parameters": CompareClauses.model_json_schema(),
}


def compare(args: dict, sources: list[dict]) -> tuple[str, dict]:
    """The reply to the model and the card content of a verified clause matrix."""
    try:
        call = CompareClauses.model_validate(args)
    except ValidationError as error:
        first = error.errors()[0]
        raise FigureRefused(f"Invalid call at {first['loc']}: {first['msg']}") from None
    block, cited, caveats = build_matrix(call.title, call.rows, call.columns, call.cells, sources)
    content = {
        "kind": "visual",
        "status": "ready",
        "title": block["title"],
        "views": [],
        "matrix": block,
        "sources": cited,
        "documents": {str(n): sources[n - 1]["filename"] for n in cited},
        "state": {"task": "matrix", "question": call.title, "items": block["rows"]},
    }
    points = sum(len(cell["points"]) for row in block["cells"] for cell in row)
    reply = {"drawn": f"matrix: {block['title']}", "verified_points": points, "caveats": caveats}
    return json.dumps(reply, ensure_ascii=False), content
