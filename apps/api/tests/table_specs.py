"""Worksheet tables for tests, read from specifications written as the model gives them."""

from openpyxl.utils.cell import get_column_letter, range_boundaries

from knowledge_assistant.documents import spreadsheets
from knowledge_assistant.tables import specify, structure
from knowledge_assistant.tables.layout import Layout, bounds, position
from knowledge_assistant.tables.structure import (
    RESERVED,
    Column,
    ColumnRole,
    Table,
    plain,
    slug,
)


def sheet(rows: list[list[object]], name: str = "Sheet") -> spreadsheets.Sheet:
    """A worksheet from values by row starting at A1, where None leaves a cell empty."""
    return spreadsheets.Sheet(
        name,
        1,
        [
            [
                spreadsheets.Cell(f"{get_column_letter(c)}{r}", value, str(value))
                for c, value in enumerate(row, 1)
                if value is not None
            ]
            for r, row in enumerate(rows, 1)
        ],
    )


def role(letter: str, kind: str, label: str, parent: str = "", period: str = "") -> ColumnRole:
    name = f"{label.lower().replace(' ', '_')}_{letter.lower()}"
    return ColumnRole(
        letter=letter, name=name, type=kind, label=label, unit="", period=period, parent=parent
    )


def table(cell_range: str, columns: list[ColumnRole], **fields: object) -> structure.TableSpec:
    return structure.TableSpec(
        cell_range=cell_range,
        header_rows=fields.get("header_rows", [1]),
        title=fields.get("title", "Injuries"),
        description="",
        columns=columns,
        rows=fields.get("rows", []),
        measures=fields.get("measures", []),
        marks=fields.get("marks", []),
    )


def grid(found: spreadsheets.Sheet) -> dict:
    return {position(cell): cell for row in found.rows for cell in row}


def read(
    found: spreadsheets.Sheet,
    *tables: structure.TableSpec,
    left: list | None = None,
) -> list[Table]:
    spec = structure.SheetSpec(tables=list(tables), left_out=left or [])
    return specify._tables(spec, found, grid(found))


def laid(
    found: spreadsheets.Sheet,
    labels: str = "A",
    header_rows: tuple[int, ...] = (1,),
    cell_range: str = "",
) -> Layout:
    """The layout of one table over the sheet's cells, its label columns given by letter."""
    cells = grid(found)
    cell_range = cell_range or bounds(list(cells))
    left, top, right, bottom = range_boundaries(cell_range)
    used = sorted({column for row, column in cells if top <= row <= bottom and left <= column})
    letters = [get_column_letter(column) for column in used if column <= right]
    roles = [role(x, "category" if x in labels else "measure", x) for x in letters]
    spec = table(cell_range, roles, header_rows=list(header_rows))
    return specify._layout(spec, found, cells, 0, 10**9, "")


def named(layout: Layout) -> list[Column]:
    """The layout's columns named by their headers, made unique, as categories and measures."""
    columns, seen = [], set(RESERVED)
    for letter, header in {**layout.labels, **layout.values}.items():
        name = slug(header) or f"column_{letter.lower()}"
        while name in seen or name.endswith("_shown"):
            name = f"{name}_{letter.lower()}"
        seen.add(name)
        kind = "category" if letter in layout.labels else "measure"
        columns.append(Column(letter, name, header, kind, plain(header.split(" / ")[-1])))
    return columns


def plain_table(
    found: spreadsheets.Sheet,
    labels: str = "A",
    header_rows: tuple[int, ...] = (1,),
    cell_range: str = "",
) -> Table:
    """The sheet's one table with columns named by their headers and no row roles."""
    layout = laid(found, labels, header_rows, cell_range)
    return Table(layout, " ".join(layout.title[:2]), "", named(layout), {}, set(), set())


SPLIT = [
    ["Item", None, "Claims", "Rate"],
    ["Total", None, 30, 3],
    ["Industry"],
    ["Farming", None, 12, 9],
    [None, "Crops", 7, ".."],
    [None, "Fishing", 5, ".."],
    ["Mining", None, 18, 4],
    ["Injury"],
    ["Gradual onset"],
    [None, "Deafness", 11, ".."],
    ["Undefined", None, 19, ".."],
]


def split() -> structure.Table:
    """A table dividing one total by industry and again by injury."""
    columns = [role("A", "category", "Item"), role("B", "category", "Part", parent="A")]
    columns += [role("C", "count", "Claims"), role("D", "measure", "Rate")]
    outer = structure.RowRole(role="group", level=1, rows=[3, 8], column="", text="")
    inner = structure.RowRole(role="group", level=2, rows=[4, 9], column="", text="")
    whole = structure.RowRole(role="total", level=0, rows=[2], column="", text="")
    part = structure.RowRole(role="subtotal", level=0, rows=[4], column="", text="")
    blank = structure.Mark(letter="D", mark="..", note="Not available.")
    given = table("A1:D11", columns, rows=[outer, inner, whole, part], marks=[blank])
    [found] = read(sheet(SPLIT), given)
    return found
