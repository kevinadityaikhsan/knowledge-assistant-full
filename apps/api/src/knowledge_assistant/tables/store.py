"""A document's tables as one DuckDB database file, and the schema card of each table."""

import os
import tempfile

import duckdb

from knowledge_assistant.tables.structure import Table, records

# Values shown on a card, so a query can match labels as the sheet writes them.
SAMPLE_ROWS = 3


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
        marks = ", ".join("?" for _ in keys)
        connection.executemany(
            f'INSERT INTO "{name}" VALUES ({marks})', [[row[key] for key in keys] for row in found]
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


def card(index: int, table: Table) -> dict:
    """What a query needs to know about a table, without its rows."""
    found = records(table)
    return {
        "table": table_name(index),
        "worksheet": table.layout.worksheet,
        "page": table.layout.page,
        "cell_range": table.layout.cell_range,
        "title": table.title,
        "description": table.description,
        "rows": len(found),
        "columns": [
            {
                "name": column.name,
                "letter": column.letter,
                "header": column.header,
                "kind": column.kind,
                "unit": column.unit,
            }
            for column in table.columns
        ],
        "groups": sorted({row["row_group"] for row in found if row["row_group"]})[:50],
        "samples": [
            {
                key: value
                for key, value in row.items()
                if not key.endswith("_shown") and value is not None
            }
            for row in found[:SAMPLE_ROWS]
        ],
        "notes": table.layout.notes[:20],
    }


def card_text(found: dict) -> str:
    """A card as text for the search that finds tables by meaning."""
    headers = "; ".join(column["header"] or column["name"] for column in found["columns"])
    return f"{found['worksheet']}: {found['title']}. {found['description']} Columns: {headers}"
