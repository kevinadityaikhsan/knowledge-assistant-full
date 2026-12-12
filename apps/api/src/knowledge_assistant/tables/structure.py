"""A table's columns and row roles, the checks of the roles a model gives, and its records."""

import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Literal

from openpyxl.utils.cell import column_index_from_string
from pydantic import BaseModel, Field

from knowledge_assistant.documents.spreadsheets import is_number
from knowledge_assistant.tables.layout import Layout

# Columns every stored table has besides its own.
RESERVED = {"_row", "row_kind", "row_group", "row_hidden", "row_unit"}
# Characters of a measure-naming text a model gives.
CELL_CHARS = 200
# Column types that hold measures and store numbers.
VALUE_TYPES = ("percent", "count", "amount", "measure", "mixed")
ColumnType = Literal[
    "percent", "count", "amount", "measure", "mixed", "period", "ordinal", "category", "text"
]
RowType = Literal["percent", "count", "amount", "measure"]
FOOTNOTE = re.compile(r"\s*(?:\([0-9]{1,2}\)|\[note [^\]]*\])", re.I)


class ColumnRole(BaseModel):
    letter: str = Field(pattern=r"^[A-Z]{1,3}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    type: ColumnType
    label: str = Field(max_length=80)
    unit: str = Field(max_length=40)
    period: str = Field(max_length=40)
    parent: str = Field(pattern=r"^([A-Z]{1,3})?$")


class Mark(BaseModel):
    letter: str = Field(pattern=r"^[A-Z]{1,3}$")
    mark: str = Field(min_length=1, max_length=40)
    note: str = Field(max_length=500)


class Measure(BaseModel):
    text: str = Field(max_length=CELL_CHARS)
    type: RowType
    unit: str = Field(max_length=40)


@dataclass
class Column:
    letter: str
    name: str
    header: str
    type: str
    label: str = ""
    unit: str = ""
    period: str = ""
    # The letter of the label column whose groups this label column divides.
    parent: str = ""

    @property
    def kind(self) -> str:
        """Whether the column stores numbers (value) or text that identifies rows (label)."""
        return "value" if self.type in VALUE_TYPES else "label"


@dataclass
class Table:
    layout: Layout
    title: str
    description: str
    columns: list[Column]
    group_rows: set[int]
    total_rows: set[int]
    subtotal_rows: set[int]
    # Each measure-naming label's phrase with the type the rows it labels or heads take.
    measures: dict[str, str] = field(default_factory=dict)
    # Each marked label or heading text with its plain text and the note its mark refers to.
    marks: dict[str, tuple[str, str]] = field(default_factory=dict)


def phrase(text: str) -> str:
    """Text as lowercase words without footnote markers, as questions and labels are compared."""
    return " ".join(re.findall(r"\w+", FOOTNOTE.sub(" ", text).casefold()))


def plain(text: str) -> str:
    """A header or label as people read it, without footnote markers or a trailing colon."""
    return FOOTNOTE.sub("", text).strip().rstrip(":").strip()


def slug(text: str) -> str:
    words = re.sub(r"\([0-9]+\)", " ", text.lower())
    name = re.sub(r"[^a-z0-9]+", "_", words).strip("_")[:50]
    return name if not name or name[0].isalpha() else f"c_{name}"


def _fraction(cell: object) -> bool:
    return cell is not None and is_number(cell) and float(cell.value) != int(float(cell.value))


def _checked(
    given: list[ColumnRole], listed: list[int], layout: Layout, strict: bool
) -> list[Column]:
    letters = [*layout.labels, *layout.values]
    roles = {role.letter: role for role in given}
    if sorted(roles) != sorted(letters) or len(given) != len(letters):
        raise ValueError("Return every listed column exactly once.")
    names = [role.name for role in given]
    if len(set(names)) != len(names) or RESERVED & set(names):
        raise ValueError(f"Column names must be unique and not one of {sorted(RESERVED)}.")
    if any(name.endswith("_shown") for name in names):
        raise ValueError("Column names must not end in _shown.")
    texts = [letter for letter in layout.labels if roles[letter].type in VALUE_TYPES]
    if texts and strict:
        raise ValueError(f"Columns {', '.join(texts)} hold text, so give them a label type.")
    # A correction that still types a text column as a measure keeps it as the category it holds.
    for letter in texts:
        roles[letter] = roles[letter].model_copy(update={"type": "category"})
    fractions = {
        letter: [row for row, cells in layout.rows.items() if _fraction(cells.get(letter))]
        for letter in layout.values
        if roles[letter].type == "count"
    }
    if (found := {k: v for k, v in fractions.items() if v}) and strict:
        listed = "; ".join(f"{k} in rows {', '.join(map(str, v[:5]))}" for k, v in found.items())
        raise ValueError(
            f"Counts are whole numbers, but {listed} hold fractions: use another type."
        )
    for letter in found:
        roles[letter] = roles[letter].model_copy(update={"type": "measure"})
    rows = set(layout.rows) | set(layout.headings)
    if not set(listed) <= rows:
        raise ValueError("Use only row numbers from the input, apart from the header rows.")
    outer = _outer_parents(roles, layout, strict)
    if strict and (fault := _period_fault([roles[letter] for letter in layout.values])):
        raise ValueError(fault)
    headers = {**layout.labels, **layout.values}
    return [
        Column(
            letter,
            roles[letter].name,
            headers[letter],
            roles[letter].type,
            plain(roles[letter].label) or plain(headers[letter].split(" / ")[-1]),
            roles[letter].unit.strip(),
            roles[letter].period.strip(),
            "" if letter in outer or letter not in layout.labels else roles[letter].parent,
        )
        for letter in letters
    ]


def _outer_parents(roles: dict[str, ColumnRole], layout: Layout, strict: bool) -> set[str]:
    """The label columns whose parent is no label column left of them, which keep no parent."""
    outer = {
        letter
        for letter in layout.labels
        if (parent := roles[letter].parent)
        and (
            parent not in layout.labels
            or column_index_from_string(parent) >= column_index_from_string(letter)
        )
    }
    if outer and strict:
        raise ValueError(
            f"A parent is a label column left of its column, which {', '.join(sorted(outer))} lack."
        )
    return outer


def _period_fault(values: list[ColumnRole]) -> str | None:
    """What keeps the columns of a measure over several periods from a row each, if anything."""
    dated = [r.letter for r in values if r.period.strip() and r.period.strip() in r.label]
    if len(dated) > 1:
        return f"The labels of columns {', '.join(dated)} name their period: leave it out of them."
    columns: dict[tuple, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for role in values:
        measure = (plain(role.label), role.type, role.unit.strip())
        columns[measure][role.period.strip()].append(role.letter)
    if all(len(by_period) < 2 for by_period in columns.values()):
        return None
    for by_period in columns.values():
        for letters in by_period.values():
            if len(letters) > 1:
                return (
                    f"Columns {' and '.join(letters)} hold one label for one period: name each "
                    "measure apart, and give one measure's columns one label."
                )
    if missing := [role.letter for role in values if not role.period.strip()]:
        return f"Columns {', '.join(missing)} name no period while others do: give each its period."
    return None


def _label_texts(layout: Layout) -> dict[str, list[str]]:
    """Each label column's texts, headings included, in sheet order."""
    texts: dict[str, list[str]] = defaultdict(list)
    for row in sorted([*layout.rows, *layout.headings]):
        cells = layout.headings.get(row) or {k: c.text for k, c in layout.rows[row].items()}
        for letter, text in cells.items():
            if letter in layout.labels:
                texts[letter].append(text)
    return texts


def _marked(marks: list[Mark], layout: Layout, strict: bool) -> dict[str, tuple[str, str]]:
    """Each label or heading text named marks end, with its text without them and their notes."""
    texts = {letter: set(found) for letter, found in _label_texts(layout).items()}
    # A mark named for a value column is its header's, which the column's label already leaves out.
    named = [m for m in marks if m.letter in layout.labels]
    # A longer mark, such as (2): beside (2), is cut before a shorter one it ends with.
    named.sort(key=lambda m: -len(m.mark.strip()))
    cut = {(letter, t): (t.strip(), []) for letter, found in texts.items() for t in found}
    used: set[int] = set()
    changed = True
    # Several marks can end one text, each cut in turn from what the last one left.
    while changed:
        changed = False
        for n, item in enumerate(named):
            mark = item.mark.strip()
            for (letter, text), (rest, notes) in cut.items():
                # A mark ends a text also when punctuation follows it, such as a closing colon.
                core = rest if rest.endswith(mark) else rest.rstrip(" :;,.")
                if letter == item.letter and core.endswith(mark) and core[: -len(mark)].strip():
                    cut[(letter, text)] = (core[: -len(mark)].strip(), [item.note.strip(), *notes])
                    used.add(n)
                    changed = True
    wrong = []
    for n, item in enumerate(named):
        # A mark of the column's header alone is left out with the header, as its label omits it.
        if n not in used and item.mark.strip() not in layout.labels[item.letter]:
            mark = item.mark.strip()
            where = [k for k, v in texts.items() if any(t.strip().endswith(mark) for t in v)]
            wrong.append(f"{mark} in {item.letter}, which ends texts of {where or 'no column'}")
    found = {
        text: (rest, "; ".join(note for note in notes if note))
        for (_, text), (rest, notes) in cut.items()
        if rest != text.strip()
    }
    if wrong and strict:
        raise ValueError(
            "Name each mark for the label column whose texts it ends, leaving text before it: "
            + "; ".join(wrong[:5])
        )
    return found


def _measured(measures: list[Measure], table: Table, strict: bool) -> Table:
    """The table with its measures, which a strict check requires for every mixed column's row."""
    if not any(column.type == "mixed" for column in table.columns):
        return table
    table.measures = {phrase(item.text): item.type for item in measures}
    table.measures.pop("", None)
    unnamed = [r["_row"] for r in records(table) if r["row_kind"] != "total" and not r["row_unit"]]
    if unnamed and strict:
        listed = ", ".join(str(row) for row in unnamed[:10])
        raise ValueError(f"Rows {listed} sit under no listed measure: list the text naming each.")
    return table


def _headed(layout: Layout, order: list[int]) -> dict[int, dict[str, int]]:
    """The heading row over each row, by the label column it stands in."""
    over: dict[str, int] = {}
    found = {}
    for row in order:
        for letter in layout.headings.get(row, {}):
            # A heading at an outer column starts over the headings inside it.
            outer = column_index_from_string(letter)
            over = {at: n for at, n in over.items() if column_index_from_string(at) < outer}
            over[letter] = row
        found[row] = dict(over)
    return found


def _covered(layout: Layout, headed: dict[int, dict[str, int]]) -> set[tuple[str, int]]:
    """The headings whose first row fills their own column, where its label takes their place."""
    seen: set[tuple[str, int]] = set()
    found = set()
    for row in (row for row in headed if row in layout.rows):
        new = set(headed[row].items()) - seen
        seen |= new
        found |= {(letter, at) for letter, at in new if letter in layout.rows[row]}
    return found


def records(table: Table) -> list[dict]:
    """The table's rows in column order, with carried labels, units and displayed values."""
    layout = table.layout
    labels = [column for column in table.columns if column.kind == "label"]
    order = sorted([*layout.rows, *layout.headings])
    parents = {column.parent for column in table.columns}
    headed = _headed(layout, order)
    # A total names itself by a heading of its own, never by one over the rows it adds up.
    shared = {
        item
        for row, over in headed.items()
        if row in layout.rows and row not in table.total_rows
        for item in over.items()
    }
    covered = _covered(layout, headed)
    group = None
    divided: dict[str, str] = {}
    found = []
    for row in order:
        if row in layout.headings:
            heading = layout.headings[row]
            if row in table.group_rows:
                group = " ".join(heading[c.letter] for c in labels if c.letter in heading) or group
                divided = {}
            continue
        cells = layout.rows[row]
        over = headed[row]
        carried = {letter: layout.headings[at][letter] for letter, at in over.items()}
        if row in table.group_rows:
            group = " ".join(cells[c.letter].text for c in labels if c.letter in cells) or group
            # Parts named by another column leave this one, where a new name starts something else.
            divided = {at: cells[at].text for at in parents & cells.keys()}
        elif any(letter in cells and cells[letter].text != divided[letter] for letter in divided):
            group, divided = None, {}
        total = row in table.total_rows
        hidden = [
            layout.headings[at][letter] for letter, at in over.items() if (letter, at) in covered
        ]
        record: dict = {
            "_row": row,
            "row_kind": "total" if total else "subtotal" if row in table.subtotal_rows else "data",
            "row_group": None if total else group,
            "row_hidden": row in layout.hidden_rows,
            "row_unit": next((u for h in hidden if (u := table.measures.get(phrase(h)))), None),
        }
        for column in table.columns:
            cell = cells.get(column.letter)
            if column.kind == "label":
                own = not total or (column.letter, over.get(column.letter)) not in shared
                carry = carried.get(column.letter) if own else None
                record[column.name] = cell.text if cell else carry
                # The innermost label or heading naming a measure gives every row its unit.
                named = table.measures.get(
                    phrase(cell.text if cell else carried.get(column.letter, ""))
                )
                record["row_unit"] = named or record["row_unit"]
            else:
                record[column.name] = float(cell.value) if cell and is_number(cell) else None
                # Displayed text is stored only when it is what the sheet shows.
                record[f"{column.name}_shown"] = cell.text if cell and cell.rendered else None
        if hidden and not total:
            # A heading no label column carries names the row's group, inside any other unnamed one.
            named = {record[column.name] for column in labels}
            outer = [group] if group and group not in named else []
            record["row_group"] = " · ".join(dict.fromkeys([*outer, *hidden]))
        found.append(record)
    return found
