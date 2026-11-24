"""A document's tables as one DuckDB database file, and the schema card of each table."""

import os
import re
import tempfile

import duckdb

from knowledge_assistant.tables.structure import Table, records

# Values shown on a card, so a query can match labels as the sheet writes them.
SAMPLE_ROWS = 3
# Characters of one header, sample value or note on a card; a card stays small in MongoDB.
CARD_CHARS = 200
NOTE_CHARS = 500
# Characters of a card's text for the search that finds tables by meaning.
CARD_TEXT_CHARS = 4000
# Distinct label values a card keeps, so a question naming a row finds its table.
LABEL_VALUES = 1000
# Characters of a label value worth matching: shorter ones match too much, longer ones are text.
VALUE_CHARS = range(3, 101)


def table_name(index: int) -> str:
    return f"t{index}"


def _create(connection: duckdb.DuckDBPyConnection, name: str, table: Table) -> None:
    columns = ['"_row" INTEGER', '"row_kind" VARCHAR', '"row_group" VARCHAR']
    for column in table.columns:
        if column.kind == "label":
            columns.append(f'"{column.name}" VARCHAR')
        else:
            columns += [f'"{column.name}" DOUBLE', f'"{column.name}_shown" VARCHAR']
    connection.execute(f'CREATE TABLE "{name}" ({", ".join(columns)})')
    found = records(table)
    if found:
        keys = list(found[0])
        listed = ", ".join(f'"{key}"' for key in keys)
        marks = ", ".join("?" for _ in keys)
        connection.executemany(
            f'INSERT INTO "{name}" ({listed}) VALUES ({marks})',
            [[row[key] for key in keys] for row in found],
        )


def database(tables: list[Table]) -> bytes:
    """The bytes of a DuckDB file holding each table as `t0`, `t1`, ... in order."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "tables.duckdb")
        with duckdb.connect(path) as connection:
            for index, table in enumerate(tables):
                _create(connection, table_name(index), table)
        with open(path, "rb") as file:
            return file.read()


def phrase(text: str) -> str:
    """Text as lowercase words without footnote markers such as "(5)", the form in which
    questions and label values are compared."""
    return " ".join(re.findall(r"\w+", re.sub(r"\([0-9]+\)", " ", text).casefold()))


def _values(table: Table, found: list[dict]) -> list[str]:
    """The table's distinct label and group values as phrases, up to LABEL_VALUES."""
    names = [column.name for column in table.columns if column.kind == "label"] + ["row_group"]
    phrases = {phrase(row[name]) for row in found for name in names if row.get(name)}
    return sorted(value for value in phrases if len(value) in VALUE_CHARS)[:LABEL_VALUES]


def _short(value: object) -> object:
    return value[:CARD_CHARS] if isinstance(value, str) else value


def card(index: int, table: Table) -> dict:
    """What a query needs to know about a table, without its rows."""
    found = records(table)
    return {
        "table": table_name(index),
        "worksheet": table.layout.worksheet,
        "page": table.layout.page,
        "cell_range": table.layout.cell_range,
        "source_range": table.layout.source_range,
        "title": table.title,
        "description": table.description,
        "rows": len(found),
        "columns": [
            {
                "name": column.name,
                "letter": column.letter,
                "header": column.header[:CARD_CHARS],
                "kind": column.kind,
                "unit": column.unit,
            }
            for column in table.columns
        ],
        "groups": [
            _short(group) for group in sorted({r["row_group"] for r in found if r["row_group"]})
        ][:50],
        "samples": [
            {
                key: _short(value)
                for key, value in row.items()
                if not key.endswith("_shown") and value is not None
            }
            for row in found[:SAMPLE_ROWS]
        ],
        "notes": [note[:NOTE_CHARS] for note in table.layout.notes[:20]],
        "values": _values(table, found),
    }


def card_text(found: dict) -> str:
    """A card as text for the search that finds tables by meaning."""
    headers = "; ".join(column["header"] or column["name"] for column in found["columns"])
    text = f"{found['worksheet']}: {found['title']}. {found['description']} Columns: {headers}"
    return text[:CARD_TEXT_CHARS]
