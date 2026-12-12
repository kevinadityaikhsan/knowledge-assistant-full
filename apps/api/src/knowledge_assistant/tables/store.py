"""A document's tables as one DuckDB database file, and the schema card of each table."""

import os
import tempfile

import duckdb

from knowledge_assistant.documents import number_formats
from knowledge_assistant.tables.observations import PERIOD, Observed, observed, totals
from knowledge_assistant.tables.structure import Column, Table, phrase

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
# Parameters of one insert statement.
INSERT_VALUES = 5000
# Characters of a label value worth matching: shorter ones match too much, longer ones are text.
VALUE_CHARS = range(3, 101)
# Marked labels a card lists with the note each mark refers to.
LISTED_MARKS = 200
# The most periods a card lists of a period column, so a query names them as they are written.
LISTED_PERIODS = 50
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


def stored(data: bytes, names: list[str]) -> dict[str, list[dict]]:
    """The rows of the named tables in a DuckDB file's bytes, in the order they were written."""
    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "tables.duckdb")
        with open(path, "wb") as file:
            file.write(data)
        with duckdb.connect(path, read_only=True) as connection:
            found = {}
            for name in names:
                result = connection.execute(f'SELECT * FROM "{name}" ORDER BY rowid')
                keys = [column[0] for column in result.description]
                found[name] = [dict(zip(keys, row, strict=True)) for row in result.fetchall()]
            return found


def workbook(tables: list[Table]) -> bytes:
    """The bytes of a DuckDB file holding a workbook's tables as `t0`, `t1`, ... in order."""
    found = {table_name(at): observed(table) for at, table in enumerate(tables)}
    return database({name: (item.columns, item.rows) for name, item in found.items()})


def _letters(found: Observed, column: Column) -> list[str]:
    """The worksheet columns a stored column comes from, several where its periods are rows."""
    return list(found.letters.get(column.name, {}).values()) or [column.letter]


def _places(table: Table, column: Column, letters: list[str]) -> int | None:
    """The decimals the sheet's formats show in a value column, or None when they leave it open."""
    if column.kind != "value":
        return None
    rows = table.layout.rows.values()
    codes = {row[letter].number_format for row in rows for letter in letters if letter in row}
    shown = [found for code in codes if (found := number_formats.shown_places(code)) is not None]
    return max(shown, default=None)


def row_label(row: dict, columns: list[Column]) -> str:
    """A row's own and carried labels as a query matches them, outermost first."""
    found = [row[c.name] for c in columns if c.kind == "label" and row.get(c.name)]
    return " · ".join(dict.fromkeys(text for text in found if text))


def _unlabelled_group(row: dict, columns: list[Column]) -> str | None:
    """A row's group, unless one of its labels already says it."""
    return row["row_group"] if row["row_group"] not in [row[c.name] for c in columns] else None


def listed_rows(columns: list[Column], found: list[dict]) -> list[dict]:
    """The first rows by their labels, group, kind and unit, which a brief shows the model."""
    return [
        {
            "_row": row["_row"],
            "labels": row_label(row, columns)[:CARD_CHARS],
            **({"group": group} if (group := _unlabelled_group(row, columns)) else {}),
            **({"kind": row["row_kind"]} if row["row_kind"] != "data" else {}),
            **({"unit": row["row_unit"]} if row.get("row_unit") else {}),
        }
        for row in found[:LISTED_ROWS]
    ]


def value_limit(tables: int) -> int:
    """Label values each of a document's cards keeps, sharing DOCUMENT_VALUES between them."""
    return min(LABEL_VALUES, DOCUMENT_VALUES // max(1, tables))


def _named(found: Observed) -> tuple[list[Column], list[dict]]:
    """The worksheet's own columns and rows behind the stored ones, each row once."""
    columns = [c for c in found.columns if not found.letters or c.name != PERIOD]
    return columns, list({row["_row"]: row for row in reversed(found.rows)}.values())[::-1]


def _values(found: Observed, limit: int) -> list[str]:
    """The table's distinct label and group values as phrases, in the order the sheet has them."""
    columns, rows = _named(found)
    names = [column.name for column in columns if column.kind == "label"] + ["row_group"]
    phrases = dict.fromkeys(phrase(row[name]) for row in rows for name in names if row.get(name))
    kept = [v for v in phrases if len(v) in VALUE_CHARS]
    return kept[:limit]


def _periods(column: Column, rows: list[dict]) -> list[str]:
    """The periods a period column names, in the sheet's order, unless too many to list."""
    if column.type != "period":
        return []
    found = list(dict.fromkeys(row[column.name] for row in rows if row[column.name]))
    return found if len(found) <= LISTED_PERIODS else []


def _short(value: object) -> object:
    return value[:CARD_CHARS] if isinstance(value, str) else value


def _described(table: Table, found: Observed) -> str:
    """The table's description with the labels whose rows add up the rows of the others."""
    wholes = "; ".join(f"{name} '{text}'" for name, text in totals(found).items())
    if not wholes:
        return table.description
    return (
        f"{table.description} Labels that add up the others of their column: {wholes}. Read one "
        "for the whole and leave it out of sums and rankings of the others."
    ).strip()


def card(index: int, table: Table, limit: int = LABEL_VALUES) -> dict:
    """What a query needs to know about a table, without its rows."""
    found = observed(table)
    rows = found.rows
    return {
        "table": table_name(index),
        "worksheet": table.layout.worksheet,
        "region": table.layout.region,
        "page": table.layout.page,
        "cell_range": table.layout.cell_range,
        "source_range": table.layout.source_range,
        "title": table.title[:CARD_CHARS],
        "description": _described(table, found),
        "rows": len(rows),
        "columns": [
            {
                "name": column.name,
                "letter": column.letter,
                "header": column.header[:CARD_CHARS],
                "type": column.type,
                "label": column.label[:CARD_CHARS],
                "unit": column.unit,
                "period": column.period,
                "parent": column.parent,
                "hidden": set(_letters(found, column)) <= table.layout.hidden_columns,
                "places": _places(table, column, _letters(found, column)),
                # A measure names its cells by period, and a period column the periods to match.
                **({"letters": found.letters[column.name]} if column.name in found.letters else {}),
                **({"values": periods} if (periods := _periods(column, rows)) else {}),
            }
            for column in found.columns
        ],
        "listed_rows": listed_rows(*_named(found)),
        "groups": [
            _short(group) for group in sorted({r["row_group"] for r in rows if r["row_group"]})
        ][:50],
        "samples": [
            {
                key: _short(value)
                for key, value in row.items()
                if not key.endswith("_shown") and value is not None
            }
            for row in rows[:SAMPLE_ROWS]
        ],
        "notes": [note[:NOTE_CHARS] for note in table.layout.notes[:20]],
        "marks": [
            {"text": _short(text), "plain": _short(plain), "note": note[:NOTE_CHARS]}
            for text, (plain, note) in list(table.marks.items())[:LISTED_MARKS]
        ],
        "values": _values(found, limit),
    }


def card_text(found: dict) -> str:
    """A card as text for the search that finds tables by meaning."""
    headers = "; ".join(c["label"] or c["header"] or c["name"] for c in found["columns"])
    text = f"{found['worksheet']}: {found['title']}. {found['description']} Columns: {headers}"
    return text[:CARD_TEXT_CHARS]
