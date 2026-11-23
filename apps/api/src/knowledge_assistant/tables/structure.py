"""A table's confirmed structure: column names, kinds and units, and its group and total rows.

The model confirms what cell positions can't settle once per table, when the document is
indexed: which numeric columns are codes, which rows head a group or total the rows above, and
names a query can use. A confirmation that doesn't fit the layout falls back to names derived
from the headers.
"""

import json
import logging
import re
from dataclasses import dataclass
from typing import Literal

from openpyxl.utils.cell import column_index_from_string
from pydantic import BaseModel, Field, ValidationError

from knowledge_assistant.clients.llm import chat_model
from knowledge_assistant.tables.layout import Layout, is_number
from knowledge_assistant.usage.tracker import UsageTracker

logger = logging.getLogger(__name__)

# Columns every stored table has besides its own.
RESERVED = {"_row", "row_kind", "row_group"}
# A layout description stays within the model's input budget; long tables show both ends.
MAX_LISTED_ROWS = 240

STRUCTURE_SYSTEM = """You confirm the structure of one spreadsheet table so code can query it.
The input lists each column with its letter, header text and sample values, and each row with
its labels. Return every listed column once:
- name: a short snake_case name for SQL, unique in the table, naming what the column holds,
  including the period or group a header gives it (for example
  secondary_overall_absence_pct or enrolments_2017_18);
- kind: label for columns that identify a row, including numeric codes and years used as
  identifiers; value for measures;
- unit: percent, count, currency code, or another unit for values; empty for labels.
Rows: group_rows are rows whose own label names the group of the rows below them, such as a
region above its local authorities. total_rows hold the total of the whole table; subtotal_rows
hold the total of a group. A group row that also carries values for its group is listed as a
group row and a subtotal row. Use only row numbers from the input.
Title and description come from the sheet's title rows and notes: what one row is, what the
values measure, the period and population, and caveats such as a year that differs from the
heading."""


class ColumnRole(BaseModel):
    letter: str = Field(pattern=r"^[A-Z]{1,3}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    kind: Literal["label", "value"]
    unit: str = Field(max_length=40)


class Structure(BaseModel):
    title: str = Field(max_length=200)
    description: str = Field(max_length=800)
    columns: list[ColumnRole] = Field(max_length=200)
    group_rows: list[int] = Field(max_length=2000)
    total_rows: list[int] = Field(max_length=2000)
    subtotal_rows: list[int] = Field(max_length=2000)


@dataclass
class Column:
    letter: str
    name: str
    header: str
    kind: str
    unit: str


@dataclass
class Table:
    layout: Layout
    title: str
    description: str
    columns: list[Column]
    group_rows: set[int]
    total_rows: set[int]
    subtotal_rows: set[int]


def slug(text: str) -> str:
    words = re.sub(r"\([0-9]+\)", " ", text.lower())
    name = re.sub(r"[^a-z0-9]+", "_", words).strip("_")[:50]
    return name if name and name[0].isalpha() else f"c_{name}".rstrip("_")


def derived(layout: Layout) -> list[Column]:
    """Names from the headers, made unique, for a table the model didn't confirm."""
    columns, seen = [], set(RESERVED)
    for kind, found in (("label", layout.labels), ("value", layout.values)):
        for letter, header in found.items():
            name = slug(header) or f"column_{letter.lower()}"
            while name in seen or name.endswith("_shown"):
                name = f"{name}_{letter.lower()}"
            seen.add(name)
            columns.append(Column(letter, name, header, kind, ""))
    return columns


def _listing(layout: Layout) -> dict:
    labels = sorted(layout.labels)
    rows = sorted([*layout.rows, *layout.headings])
    if len(rows) > MAX_LISTED_ROWS:
        rows = [*rows[: MAX_LISTED_ROWS - 40], *rows[-40:]]
    listed = []
    for row in rows:
        if row in layout.headings:
            listed.append({"row": row, "heading": layout.headings[row]})
            continue
        cells = layout.rows[row]
        values = [letter for letter in layout.values if letter in cells]
        listed.append(
            {
                "row": row,
                "labels": {letter: cells[letter].text for letter in labels if letter in cells},
                "first_value": cells[values[0]].text if values else None,
            }
        )
    samples = {}
    for letter in [*layout.labels, *layout.values]:
        found = [cells[letter] for cells in layout.rows.values() if letter in cells]
        samples[letter] = [cell.text for cell in found[:3]]
    return {
        "worksheet": layout.worksheet,
        "title_rows": layout.title,
        "notes": layout.notes[:20],
        "columns": [
            {"letter": letter, "header": header, "samples": samples[letter]}
            for letter, header in [*layout.labels.items(), *layout.values.items()]
        ],
        "rows": listed,
        "listed_rows": len(listed),
        "all_rows": len(layout.rows) + len(layout.headings),
    }


def _checked(structure: Structure, layout: Layout) -> list[Column]:
    letters = [*layout.labels, *layout.values]
    roles = {role.letter: role for role in structure.columns}
    if sorted(roles) != sorted(letters) or len(structure.columns) != len(letters):
        raise ValueError("Return every listed column exactly once.")
    names = [role.name for role in structure.columns]
    if len(set(names)) != len(names) or RESERVED & set(names):
        raise ValueError(f"Column names must be unique and not one of {sorted(RESERVED)}.")
    if any(name.endswith("_shown") for name in names):
        raise ValueError("Column names must not end in _shown.")
    rows = set(layout.rows) | set(layout.headings)
    listed = structure.group_rows + structure.total_rows + structure.subtotal_rows
    if not set(listed) <= rows:
        raise ValueError("Use only row numbers from the input.")
    headers = {**layout.labels, **layout.values}
    return [
        Column(letter, roles[letter].name, headers[letter], roles[letter].kind, roles[letter].unit)
        for letter in letters
    ]


async def confirm(layout: Layout, tracker: UsageTracker) -> Table:
    """The table with the model's confirmed structure; one correction is allowed, then the
    names derived from the headers stand."""
    model = chat_model("analyze").with_structured_output(Structure, method="json_schema")
    request = _listing(layout)
    for attempt in range(2):
        try:
            structure: Structure = await model.ainvoke(
                [("system", STRUCTURE_SYSTEM), ("human", json.dumps(request, ensure_ascii=False))],
                config={"callbacks": [tracker]},
            )
            columns = _checked(structure, layout)
        except (ValueError, ValidationError) as error:
            if attempt:
                logger.warning("Table structure of %s fell back to headers", layout.worksheet)
                return _fallback(layout)
            request |= {"previous_error": str(error)}
            continue
        return Table(
            layout,
            structure.title or " ".join(layout.title[:2]),
            structure.description,
            columns,
            set(structure.group_rows),
            set(structure.total_rows),
            set(structure.subtotal_rows),
        )
    return _fallback(layout)


def _fallback(layout: Layout) -> Table:
    return Table(layout, " ".join(layout.title[:2]), "", derived(layout), set(), set(), set())


def records(table: Table) -> list[dict]:
    """The table's rows: labels carried down from the headings and group rows above them, the
    values as numbers, and each value as the sheet displays it."""
    layout = table.layout
    labels = [column for column in table.columns if column.kind == "label"]
    values = [column for column in table.columns if column.kind == "value"]
    order = sorted([*layout.rows, *layout.headings])
    carried: dict[str, str] = {}
    group = None
    found = []
    for row in order:
        if row in layout.headings:
            heading = layout.headings[row]
            for letter, text in heading.items():
                carried[letter] = text
                # A heading at an outer column starts over the headings inside it.
                outer = column_index_from_string(letter)
                for inner in [
                    c.letter for c in labels if column_index_from_string(c.letter) > outer
                ]:
                    carried.pop(inner, None)
            continue
        cells = layout.rows[row]
        if row in table.group_rows:
            group = " ".join(cells[c.letter].text for c in labels if c.letter in cells) or group
        record: dict = {
            "_row": row,
            "row_kind": "total"
            if row in table.total_rows
            else "subtotal"
            if row in table.subtotal_rows
            else "data",
            "row_group": group,
        }
        for column in labels:
            cell = cells.get(column.letter)
            record[column.name] = cell.text if cell else carried.get(column.letter)
        for column in values:
            cell = cells.get(column.letter)
            record[column.name] = float(cell.value) if cell and is_number(cell) else None
            record[f"{column.name}_shown"] = cell.text if cell else None
        found.append(record)
    return found
