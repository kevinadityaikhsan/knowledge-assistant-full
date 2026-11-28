"""A document's tables as one DuckDB database file, and the schema card of each table."""

import os
import re
import tempfile

import duckdb

from knowledge_assistant.tables.structure import Table, records

# Values shown on a card, so a query can match labels as the sheet writes them.
SAMPLE_ROWS = 3
# Distinct row labels carried in table briefs so a first visual call can name rows directly.
BRIEF_LABELS = 30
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


def table_name(index: int) -> str:
    return f"t{index}"


def write_rows(
    connection: duckdb.DuckDBPyConnection, name: str, columns_meta: list[dict], found: list[dict]
) -> None:
    """Create one typed DuckDB table from column metadata and row dictionaries."""
    columns = [
        '"_row" INTEGER',
        '"row_kind" VARCHAR',
        '"row_group" VARCHAR',
        '"row_hidden" BOOLEAN',
        '"row_unit" VARCHAR',
    ]
    for column in columns_meta:
        if column["kind"] == "label":
            columns.append(f'"{column["name"]}" VARCHAR')
        else:
            columns += [f'"{column["name"]}" DOUBLE', f'"{column["name"]}_shown" VARCHAR']
    connection.execute(f'CREATE TABLE "{name}" ({", ".join(columns)})')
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


def _create(connection: duckdb.DuckDBPyConnection, name: str, table: Table) -> None:
    meta = [{"name": col.name, "kind": col.kind} for col in table.columns]
    write_rows(connection, name, meta, records(table))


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
    """Text as lowercase words without footnote markers, as questions and labels are compared."""
    return " ".join(re.findall(r"\w+", re.sub(r"\([0-9]{1,2}\)", " ", text).casefold()))


def value_limit(tables: int) -> int:
    """Label values each of a document's cards keeps, sharing DOCUMENT_VALUES between them."""
    return min(LABEL_VALUES, DOCUMENT_VALUES // max(1, tables))


def _values(table: Table, found: list[dict], limit: int) -> list[str]:
    """The table's distinct label and group values as phrases, in the order the sheet has them."""
    names = [column.name for column in table.columns if column.kind == "label"] + ["row_group"]
    phrases = dict.fromkeys(phrase(row[name]) for row in found for name in names if row.get(name))
    kept = [v for v in phrases if len(v) in VALUE_CHARS and v not in SUMMARY_WORDS]
    return kept[:limit]


def _row_labels(table: Table, found: list[dict]) -> list[str]:
    """Up to BRIEF_LABELS distinct raw label values in sheet order for table briefs."""
    names = [column.name for column in table.columns if column.kind == "label"]
    seen = dict.fromkeys(
        row[name].strip()[:CARD_CHARS]
        for row in found
        for name in names
        if isinstance(row.get(name), str) and row[name].strip()
    )
    return list(seen)[:BRIEF_LABELS]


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
                "kind": column.kind,
                "type": column.type,
                "label": column.label[:CARD_CHARS],
                "unit": column.unit,
                "period": column.period,
                "hidden": column.letter in table.layout.hidden_columns,
            }
            for column in table.columns
        ],
        "groups": [
            _short(group) for group in sorted({r["row_group"] for r in found if r["row_group"]})
        ][:50],
        "row_labels": _row_labels(table, found),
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
    headers = "; ".join(
        column.get("label") or column["header"] or column["name"] for column in found["columns"]
    )
    text = f"{found['worksheet']}: {found['title']}. {found['description']} Columns: {headers}"
    return text[:CARD_TEXT_CHARS]
