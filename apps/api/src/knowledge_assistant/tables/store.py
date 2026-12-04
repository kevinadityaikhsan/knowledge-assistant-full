"""A document's tables as one DuckDB database file, and the schema card of each table."""

import os
import tempfile

import duckdb

from knowledge_assistant.documents import number_formats
from knowledge_assistant.tables.structure import Column, Table, phrase, plain, records

# Values shown on a card, so a query can match labels as the sheet writes them.
SAMPLE_ROWS = 3
# Characters of one header or sample value on a card, keeping cards small in MongoDB.
CARD_CHARS = 200
NOTE_CHARS = 500
# Characters of a card's text for the search that finds tables by meaning.
CARD_TEXT_CHARS = 4000
# Distinct label values a card keeps, so a question naming a row finds its table.
LABEL_VALUES = 1000
# Label values across a document's cards, which keeps the document within MongoDB's 16 MB.
DOCUMENT_VALUES = 20_000
# Labels that summarize rows rather than name one, which many tables share.
SUMMARY_WORDS = {
    "all",
    "grand total",
    "none",
    "other",
    "others",
    "subtotal",
    "total",
    "totals",
    "unclassified",
    "unknown",
}
# Parameters of one insert statement.
INSERT_VALUES = 5000
# Characters of a label value worth matching: shorter ones match too much, longer ones are text.
VALUE_CHARS = range(3, 101)
# Rows a card lists by their labels, so a first query can name rows without describing the table.
LISTED_ROWS = 30


def table_name(index: int) -> str:
    return f"t{index}"


def write(
    connection: duckdb.DuckDBPyConnection, name: str, columns: list[Column], found: list[dict]
) -> None:
    """One table with the stored row columns, its own columns and their displayed text."""
    stored = [
        '"_row" INTEGER',
        '"row_kind" VARCHAR',
        '"row_group" VARCHAR',
        '"row_hidden" BOOLEAN',
        '"row_unit" VARCHAR',
    ]
    for column in columns:
        if column.kind == "label":
            stored.append(f'"{column.name}" VARCHAR')
        else:
            stored += [f'"{column.name}" DOUBLE', f'"{column.name}_shown" VARCHAR']
    connection.execute(f'CREATE TABLE "{name}" ({", ".join(stored)})')
    if not found:
        return
    keys = list(found[0])
    listed = ", ".join(f'"{key}"' for key in keys)
    marks = "(" + ", ".join("?" for _ in keys) + ")"
    # Many rows go in each statement, since DuckDB inserts parameter rows one at a time slowly.
    size = max(1, INSERT_VALUES // len(keys))
    for start in range(0, len(found), size):
        batch = found[start : start + size]
        connection.execute(
            f'INSERT INTO "{name}" ({listed}) VALUES {", ".join([marks] * len(batch))}',
            [row[key] for row in batch for key in keys],
        )


def database(tables: dict[str, tuple[list[Column], list[dict]]]) -> bytes:
    """The bytes of a DuckDB file holding each named table's columns and rows."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "tables.duckdb")
        with duckdb.connect(path) as connection:
            for name, (columns, found) in tables.items():
                write(connection, name, columns, found)
        with open(path, "rb") as file:
            return file.read()


def workbook(tables: list[Table]) -> bytes:
    """The bytes of a DuckDB file holding a workbook's tables as `t0`, `t1`, ... in order."""
    return database({table_name(at): (t.columns, records(t)) for at, t in enumerate(tables)})


def _places(table: Table, column: Column) -> int | None:
    """The decimals the sheet's formats show in a value column, or None when they leave it open."""
    if column.kind != "value":
        return None
    rows = table.layout.rows.values()
    codes = {row[column.letter].number_format for row in rows if column.letter in row}
    shown = [found for code in codes if (found := number_formats.shown_places(code)) is not None]
    return max(shown, default=None)


def row_label(row: dict, columns: list[Column]) -> str:
    """A row's own and carried labels as people read them, outermost first."""
    found = [plain(row[c.name]) for c in columns if c.kind == "label" and row.get(c.name)]
    return " · ".join(dict.fromkeys(text for text in found if text))


def listed_rows(columns: list[Column], found: list[dict]) -> list[dict]:
    """The first rows by their labels, kind and unit, which a brief shows the answering model."""
    return [
        {
            "_row": row["_row"],
            "labels": row_label(row, columns)[:CARD_CHARS],
            **({"kind": row["row_kind"]} if row["row_kind"] != "data" else {}),
            **({"unit": row["row_unit"]} if row.get("row_unit") else {}),
        }
        for row in found[:LISTED_ROWS]
    ]


def value_limit(tables: int) -> int:
    """Label values each of a document's cards keeps, sharing DOCUMENT_VALUES between them."""
    return min(LABEL_VALUES, DOCUMENT_VALUES // max(1, tables))


def _values(table: Table, found: list[dict], limit: int) -> list[str]:
    """The table's distinct label and group values as phrases, in the order the sheet has them."""
    names = [column.name for column in table.columns if column.kind == "label"] + ["row_group"]
    phrases = dict.fromkeys(phrase(row[name]) for row in found for name in names if row.get(name))
    kept = [v for v in phrases if len(v) in VALUE_CHARS and v not in SUMMARY_WORDS]
    return kept[:limit]


def _short(value: object) -> object:
    return value[:CARD_CHARS] if isinstance(value, str) else value


def card(index: int, table: Table, limit: int = LABEL_VALUES) -> dict:
    """What a query needs to know about a table, without its rows."""
    found = records(table)
    return {
        "table": table_name(index),
        "worksheet": table.layout.worksheet,
        "region": table.layout.region,
        "page": table.layout.page,
        "cell_range": table.layout.cell_range,
        "source_range": table.layout.source_range,
        "title": table.title[:CARD_CHARS],
        "description": table.description,
        "rows": len(found),
        "columns": [
            {
                "name": column.name,
                "letter": column.letter,
                "header": column.header[:CARD_CHARS],
                "type": column.type,
                "label": column.label[:CARD_CHARS],
                "unit": column.unit,
                "period": column.period,
                "hidden": column.letter in table.layout.hidden_columns,
                "places": _places(table, column),
            }
            for column in table.columns
        ],
        "listed_rows": listed_rows(table.columns, found),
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
        "values": _values(table, found, limit),
    }


def card_text(found: dict) -> str:
    """A card as text for the search that finds tables by meaning."""
    headers = "; ".join(c["label"] or c["header"] or c["name"] for c in found["columns"])
    text = f"{found['worksheet']}: {found['title']}. {found['description']} Columns: {headers}"
    return text[:CARD_TEXT_CHARS]
