"""Tables read while indexing a spreadsheet: their DuckDB file, cards, slices and search inputs."""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import NamedTuple

import bson
from openpyxl.utils.cell import column_index_from_string, get_column_letter, range_boundaries

from knowledge_assistant.clients import storage
from knowledge_assistant.clients.llm import finish_calls
from knowledge_assistant.clients.mongo import documents
from knowledge_assistant.documents.spreadsheets import Sheet, invalid
from knowledge_assistant.lineage import activity
from knowledge_assistant.tables.layout import (
    Layout,
    box,
    context_cells,
    heading,
    lead,
    notes,
    position,
    text_rows,
)
from knowledge_assistant.tables.specify import has_numbers, specify, workbook_notes
from knowledge_assistant.tables.store import CARD_CHARS, card, row_labels, table_name, workbook
from knowledge_assistant.tables.structure import Table
from knowledge_assistant.usage.tracker import UsageTracker

# Worksheets specified at once.
CONCURRENCY = 4
# The cards' share of a document record within MongoDB's 16 MB, leaving room for its other fields.
MAX_CARDS_BYTES = 12 * 1024 * 1024


class SearchInputs(NamedTuple):
    """What a table's passages are written from, and what its own passages are found by."""

    lead: str
    heading: str
    notes: str
    # The rows that name the table's columns, its own columns and those naming its rows, by number.
    header_rows: list[int]
    columns: list[int]
    labels: set[int]
    cells: list[str]
    text_rows: set[int]
    found_by: dict


def _fitted(tables: list[Table]) -> list[dict]:
    """The cards, without their sample rows when those exceed MAX_CARDS_BYTES."""
    cards = [card(index, table) for index, table in enumerate(tables)]
    if len(bson.encode({"tables": cards})) > MAX_CARDS_BYTES:
        cards = [{**found, "samples": [], "cut": True} for found in cards]
        if len(bson.encode({"tables": cards})) > MAX_CARDS_BYTES:
            raise invalid("The workbook has more or wider tables than one document can index.")
    return cards


def tabled(parsed: list[Sheet]) -> list[Sheet]:
    """The worksheets holding numbers, each of which the model specifies."""
    return [sheet for sheet in parsed if has_numbers(sheet)]


async def worksheet_tables(
    parsed: list[Sheet], tracker: UsageTracker, done: Callable[[int], Awaitable[None]]
) -> tuple[list[Table], list[dict]]:
    """The workbook's tables in worksheet order, and the kept answer of each worksheet read."""

    async def one(sheet: Sheet) -> tuple[list[Table], str | None]:
        found = await specify(sheet, workbook_notes(parsed, sheet), tracker)
        await done(1)
        return found

    sheets = tabled(parsed)
    found = await finish_calls((partial(one, sheet) for sheet in sheets), CONCURRENCY)
    answers = [
        {"worksheet": sheet.name, "answer": answer}
        for sheet, (_, answer) in zip(sheets, found, strict=True)
        if answer
    ]
    return [table for tables, _ in found for table in tables], answers


def _slice(sheet: Sheet, inside: Callable[[int, int], bool], region: str) -> Sheet:
    """The sheet's cells inside a region, with the merges that start there."""
    rows = [[cell for cell in row if inside(*position(cell))] for row in sheet.rows]
    merged = [
        span
        for span in sheet.merged
        if inside(range_boundaries(span)[1], range_boundaries(span)[0])
    ]
    return Sheet(
        sheet.name,
        sheet.page,
        [row for row in rows if row],
        merged,
        sheet.hidden,
        sheet.tables,
        sheet.hidden_rows,
        sheet.hidden_columns,
        region,
        sheet.filter_range,
    )


def _area(found: Layout) -> Callable[[int, int], bool]:
    """Whether a position lies in the table's range or among its title and note cells."""
    left, top, right, bottom = range_boundaries(found.cell_range)
    cited = {*found.title_cells, *found.note_cells}
    return lambda row, column: (
        (top <= row <= bottom and left <= column <= right)
        or f"{get_column_letter(column)}{row}" in cited
    )


def slices(parsed: list[Sheet], tables: list[Table]) -> list[Sheet]:
    """Each worksheet cut into its tables and the rest, so search reads a table's rows once."""
    found = []
    for sheet in parsed:
        own = [table.layout for table in tables if table.layout.worksheet == sheet.name]
        areas = [(found.region, _area(found)) for found in own]
        found += [_slice(sheet, inside, region) for region, inside in areas]
        rest = _slice(
            sheet,
            lambda row, column, areas=areas: not any(inside(row, column) for _, inside in areas),
            "other" if areas else "",
        )
        if rest.rows:
            found.append(rest)
    return found


def search_inputs(index: int, table: Table) -> SearchInputs:
    """The table's own text with its cells, name, title and row labels, and its row passages."""
    found = table.layout
    letters = {column.letter for column in table.columns if column.type == "text"}
    return SearchInputs(
        lead(found),
        heading(found),
        notes(found, table.marks),
        found.header_rows,
        list(range(box(found.cell_range)[0], box(found.cell_range)[1] + 1)),
        {column_index_from_string(letter) for letter in found.labels},
        context_cells(found),
        text_rows(found, letters),
        {
            "table": table_name(index),
            "title": table.title[:CARD_CHARS],
            "row_labels": row_labels(table),
        },
    )


async def index_tables(document: dict, tables: list[Table], answers: list[dict]) -> int:
    """Stores the tables with their cards beside the answers that specify them, and counts them."""
    cards = await asyncio.to_thread(_fitted, tables)
    if cards:
        data = await asyncio.to_thread(workbook, tables)
        await storage.put_file(str(document["_id"]), "tables", data)
    found = {"tables": cards, "tables_answers": answers, "tables_activity": activity()}
    await documents.update_one({"_id": document["_id"]}, {"$set": found})
    return len(cards)
