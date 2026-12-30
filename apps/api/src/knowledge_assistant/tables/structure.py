"""A table's columns and row roles, the checks of the roles a model gives, and its records."""

import itertools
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
# What parts the groups a row stands in, outermost first.
GROUPED = " · "
# Characters of a measure-naming text a model gives.
CELL_CHARS = 200
# Column types that hold measures and store numbers.
VALUE_TYPES = ("percent", "count", "amount", "measure", "mixed")
ColumnType = Literal[
    "percent", "count", "amount", "measure", "mixed", "period", "ordinal", "category", "text"
]
RowType = Literal["percent", "count", "amount", "measure"]
RANGE = r"^[A-Z]{1,3}[0-9]{1,7}:[A-Z]{1,3}[0-9]{1,7}$"


# A length limit ends a model's text in mid-sentence, so only texts matched to cells carry one.
class ColumnRole(BaseModel):
    letter: str = Field(pattern=r"^[A-Z]{1,3}$")
    name: str = Field(pattern=r"^[a-z][a-z0-9_]{0,59}$")
    type: ColumnType
    label: str
    unit: str
    period: str
    parent: str = Field(pattern=r"^([A-Z]{1,3})?$")


class Mark(BaseModel):
    letter: str = Field(pattern=r"^[A-Z]{1,3}$")
    mark: str = Field(min_length=1, max_length=40)
    note: str


class Measure(BaseModel):
    text: str = Field(max_length=CELL_CHARS)
    type: RowType
    unit: str


class RowRole(BaseModel):
    role: Literal["group", "total", "subtotal"]
    level: int = Field(ge=0, le=20)
    rows: list[int] = Field(max_length=2000)
    column: str = Field(pattern=r"^([A-Z]{1,3})?$")
    text: str = Field(max_length=200)


class TableSpec(BaseModel):
    cell_range: str = Field(pattern=RANGE)
    header_rows: list[int] = Field(max_length=10)
    title: str
    description: str
    columns: list[ColumnRole] = Field(max_length=200)
    rows: list[RowRole] = Field(max_length=200)
    measures: list[Measure] = Field(max_length=200)
    marks: list[Mark] = Field(max_length=200)


class LeftOut(BaseModel):
    cell_range: str = Field(pattern=RANGE)
    reason: str


class SheetSpec(BaseModel):
    tables: list[TableSpec] = Field(max_length=50)
    left_out: list[LeftOut] = Field(max_length=50)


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
    # Each group row with its level, 1 for a group inside no other.
    group_rows: dict[int, int]
    total_rows: set[int]
    subtotal_rows: set[int]
    # Each measure-naming label's phrase with the type the rows it labels or heads take.
    measures: dict[str, str] = field(default_factory=dict)
    # Each sign and each marked label, heading or period, with its plain text and its meaning.
    marks: dict[str, tuple[str, str]] = field(default_factory=dict)
    # Each row of a mixed column whose block states its kind of quantity, with that kind.
    row_types: dict[int, str] = field(default_factory=dict)


def phrase(text: str) -> str:
    """Text as lowercase words, as questions and labels are compared."""
    return " ".join(re.findall(r"\w+", text.casefold()))


def plain(text: str) -> str:
    """A header or label as its page prints it, on one line."""
    return " ".join(text.split())


def slug(text: str) -> str:
    words = re.sub(r"\([0-9]+\)", " ", text.lower())
    name = re.sub(r"[^a-z0-9]+", "_", words).strip("_")[:50]
    return name if not name or name[0].isalpha() else f"c_{name}"


def _fraction(cell: object) -> bool:
    return cell is not None and is_number(cell) and float(cell.value) != int(float(cell.value))


def _header(text: str, marks: dict[str, tuple[str, str]]) -> str:
    """A value column's header without the marks on its period."""
    return " / ".join(marks.get(part, (part,))[0] for part in text.split(" / "))


def _period(role: ColumnRole, text: str, header: str) -> str:
    """The period a value column's header names, without its marks."""
    given = role.period.strip()
    if not given or given not in text:
        return given
    # The model can give the period with its marks, so its longest beginning still there is it.
    kept = next(given[:n] for n in range(len(given), 0, -1) if given[:n] in header).strip()
    word = re.search(rf"{re.escape(kept)}\w*", header).group()
    if word != kept:
        raise ValueError(
            f"The header of column {role.letter} goes on after its period {kept} to {word}: "
            "list that ending as a mark of the column, or give the whole as the period."
        )
    return kept


def _checked(
    given: list[ColumnRole], listed: list[int], layout: Layout, marks: dict[str, tuple[str, str]]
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
    if texts:
        raise ValueError(f"Columns {', '.join(texts)} hold text, so give them a label type.")
    fractions = {
        letter: [row for row, cells in layout.rows.items() if _fraction(cells.get(letter))]
        for letter in layout.values
        if roles[letter].type == "count"
    }
    if found := {k: v for k, v in fractions.items() if v}:
        listed = "; ".join(f"{k} in rows {', '.join(map(str, v[:5]))}" for k, v in found.items())
        raise ValueError(
            f"Counts are whole numbers, but {listed} hold fractions: use another type."
        )
    rows = set(layout.rows) | set(layout.headings)
    if not set(listed) <= rows:
        raise ValueError("Use only row numbers from the input, apart from the header rows.")
    _check_parents(roles, layout)
    cut = {letter: _header(text, marks) for letter, text in layout.values.items()}
    headers = {**layout.labels, **cut}
    columns = [
        Column(
            letter,
            roles[letter].name,
            headers[letter],
            roles[letter].type,
            plain(roles[letter].label) or plain(headers[letter].split(" / ")[-1]),
            roles[letter].unit.strip(),
            _period(roles[letter], layout.values.get(letter, ""), headers[letter]),
            roles[letter].parent if letter in layout.labels else "",
        )
        for letter in letters
    ]
    # Columns the headers tell apart are told apart before a shared label is judged one measure.
    for shared in _collisions(columns):
        if ends := _unexplained(shared):
            raise ValueError(
                f"The header goes on after its period with {'; '.join(ends)}: list that ending as "
                "a mark of the column, or give its measure a label of its own."
            )
        _told_apart(shared)
    if fault := _period_fault([column for column in columns if column.kind == "value"]):
        raise ValueError(fault)
    return columns


def _collisions(columns: list[Column]) -> list[list[Column]]:
    """The value columns sharing one label whose headers differ in more than their period."""
    shared: dict[str, list[Column]] = {}
    for column in columns:
        if column.kind == "value":
            shared.setdefault(column.label, []).append(column)
    return [
        columns
        for columns in shared.values()
        if len({tuple(map(phrase, _header_parts(c))) for c in columns}) > 1
    ]


def _header_parts(column: Column) -> list[str]:
    """The parts of a column's header with its period left out of each."""
    parts = column.header.split(" / ")
    cut = [p.replace(column.period, " ") if column.period else p for p in parts]
    return [" ".join(p.split()) for p in cut if phrase(p)]


def _unexplained(columns: list[Column]) -> list[str]:
    """What follows its period in the header of a column that alone gives the measure for it."""
    found = []
    for column in columns:
        others = [c for c in columns if c is not column]
        bare = any(c.period in c.header.split(" / ") for c in others if c.period)
        if not column.period or not bare or column.period in {c.period for c in others}:
            continue
        for part in column.header.split(" / "):
            if part.startswith(column.period) and phrase(part[len(column.period) :]):
                found.append(f"{part[len(column.period) :].strip()} in {column.letter}")
    return found


def _told_apart(columns: list[Column]) -> None:
    """Each column's label with the parts of its header that the others' headers lack."""
    parts = [_header_parts(c) for c in columns]
    common = set.intersection(*({phrase(p) for p in found} for found in parts))
    for column, found in zip(columns, parts, strict=True):
        if extra := [plain(p) for p in found if phrase(p) not in common]:
            column.label = f"{column.label}, {', '.join(extra)}"


def _check_parents(roles: dict[str, ColumnRole], layout: Layout) -> None:
    """Refuses a label column's parent that is no label column left of it."""
    outer = {
        letter
        for letter in layout.labels
        if (parent := roles[letter].parent)
        and (
            parent not in layout.labels
            or column_index_from_string(parent) >= column_index_from_string(letter)
        )
    }
    if outer:
        raise ValueError(
            f"A parent is a label column left of its column, which {', '.join(sorted(outer))} lack."
        )


def _period_fault(values: list[Column]) -> str | None:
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


def _naming_texts(layout: Layout) -> dict[str, list[str]]:
    """Each label column's texts and each heading, by the column it stands in, in sheet order."""
    texts: dict[str, list[str]] = defaultdict(list)
    for row in sorted([*layout.rows, *layout.headings]):
        if row in layout.headings:
            cells = layout.headings[row]
        else:
            cells = {k: c.text for k, c in layout.rows[row].items() if k in layout.labels}
        for letter, text in cells.items():
            texts[letter].append(text)
    return texts


def _before(text: str, mark: str) -> str:
    """The text without a mark that ends it or a word in it, or nothing when the mark does not."""
    # A mark ends a text also when punctuation follows it, such as a closing colon.
    core = text if text.endswith(mark) else text.rstrip(" :;,.")
    # Notes can name a mark without the brackets it stands in, as P for (P).
    forms = [mark, f"({mark})", f"[{mark}]"]
    for form in forms:
        if core.endswith(form):
            return core[: -len(form)].strip()
    # A mark of more than letters and digits can end a word inside a text too.
    within = "|".join(re.escape(form) for form in forms if not form.isalnum())
    inside = re.search(rf"(?<=\w)(?:{within})(?=\s)", text)
    return text[: inside.start()] + text[inside.end() :] if inside else ""


def _placed(mark: Mark, texts: dict[str, list[str]], layout: Layout) -> Mark:
    """The mark in the one column whose texts it ends, when the column it names has none."""
    text = mark.mark.strip()
    ends = [k for k, found in texts.items() if any(_before(t, text) for t in found)]
    if mark.letter in ends or text in layout.labels.get(mark.letter, "") or len(ends) != 1:
        return mark
    return mark.model_copy(update={"letter": ends[0]})


def _cut(text: str, marks: list[Mark], whole: str = "") -> tuple[str, list[Mark]]:
    """The text without the marks that end it, never shorter than its whole, and those marks."""
    # A mark ends a text once, so a number as a mark never takes the text's own last digit too.
    left: dict[str, Mark] = {}
    for mark in marks:
        left.setdefault(mark.mark.strip(), mark)
    rest, ended = text, []

    def shorter(mark: str) -> str:
        kept = _before(rest, mark)
        return kept if kept.startswith(whole) else ""

    # Several marks can end one text, each cut in turn from what the last one left.
    while mark := next(filter(shorter, left), None):
        rest = shorter(mark)
        ended.insert(0, left.pop(mark))
    return rest, ended


def _meaning(ended: list[Mark]) -> str:
    """What the marks ending a text say, each note once."""
    return "; ".join(dict.fromkeys(note for mark in ended if (note := mark.note.strip())))


def _marked_periods(spec: TableSpec, layout: Layout) -> dict[str, tuple[str, str]]:
    """Each part of a value column's header that opens with its period and that marks end."""
    marks = [mark for mark in spec.marks if mark.letter in layout.values]
    found = {}
    for role in (role for role in spec.columns if role.period.strip()):
        given = role.period.strip()
        # One mark can be named for one column alone, and a column's own note on it comes first.
        marks.sort(key=lambda m: (-len(m.mark.strip()), m.letter != role.letter))
        whole, _ = _cut(given, [mark for mark in marks if mark.letter == role.letter])
        for part in layout.values.get(role.letter, "").split(" / "):
            # A mark after other words, as in "Enrolments in 2019 (1)", can speak of those instead.
            if not part.strip().startswith(given):
                continue
            rest, ended = _cut(part, marks, whole)
            if ended:
                found[part] = (rest, _meaning(ended))
    return found


def _signs(spec: TableSpec, layout: Layout) -> dict[str, tuple[str, str]]:
    """Each named mark that fills cells of value columns in place of a value, with its meaning."""
    cells = {row[k].text.strip() for row in layout.rows.values() for k in layout.values if k in row}
    named = {mark.mark.strip(): mark.note.strip() for mark in spec.marks}
    return {text: (text, note) for text, note in named.items() if text in cells}


def _marked(spec: TableSpec, layout: Layout) -> tuple[dict[str, tuple[str, str]], list[str]]:
    """Each text marks end, without them and with their notes, and the faults of misplaced marks."""
    # The marked texts stay in sheet order, so one worksheet is always described in one way.
    texts = {letter: [*dict.fromkeys(found)] for letter, found in _naming_texts(layout).items()}
    signs = _signs(spec, layout)
    ending = [m for m in spec.marks if m.mark.strip() not in signs]
    placed = [_placed(m, texts, layout) for m in ending if m.letter not in layout.values]
    # A mark named twice for one column, as placing can make it, is one mark.
    named = list({(m.letter, m.mark.strip()): m for m in placed}.values())
    # A longer mark, such as (2): beside (2), is cut before a shorter one it ends with.
    named.sort(key=lambda m: -len(m.mark.strip()))
    found = signs | _marked_periods(spec, layout)
    used: set[tuple[str, str]] = set()
    for letter, listed in texts.items():
        marks = [mark for mark in named if mark.letter == letter]
        for text in listed:
            rest, ended = _cut(text, marks)
            used |= {(letter, mark.mark) for mark in ended}
            if ended:
                found[text] = (rest, _meaning(ended))
    wrong = []
    for item in named:
        mark = item.mark.strip()
        # A mark of the column's header alone is left out with the header, as its label omits it.
        if (item.letter, item.mark) not in used and mark not in layout.labels.get(item.letter, ""):
            where = [k for k, v in texts.items() if any(_before(t, mark) for t in v)]
            wrong.append(f"{mark} in {item.letter}, which ends texts of {where or 'no column'}")
    if not wrong:
        return found, []
    return found, [
        (
            "Name each mark for the column whose texts or header's period it ends, leaving text "
            f"before it: {'; '.join(wrong[:5])}."
        )
    ]


def _measured(measures: list[Measure], table: Table, required: bool) -> Table:
    """The table with its measures, which can be required for every mixed column's row."""
    if not any(column.type == "mixed" for column in table.columns):
        return table
    table.measures = {phrase(item.text): item.type for item in measures}
    table.measures.pop("", None)
    rows = records(table)
    unnamed = [r["_row"] for r in rows if r["row_kind"] != "total" and not r["row_unit"]]
    if unnamed and required:
        listed = ", ".join(str(row) for row in unnamed[:10])
        raise ValueError(f"Rows {listed} sit under no listed measure: list the text naming each.")
    mixed = [column.letter for column in table.columns if column.type == "mixed"]
    counted = [
        r["_row"]
        for r in rows
        if r["row_unit"] == "count"
        and any(_fraction(table.layout.rows[r["_row"]].get(letter)) for letter in mixed)
    ]
    if counted and required:
        listed = ", ".join(str(row) for row in counted[:10])
        raise ValueError(f"Rows {listed} are counts by their measure or block but hold fractions.")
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


def without_marks(table: Table, text: str | None) -> str | None:
    """A label or heading text without the marks named for it."""
    return table.marks.get(text, (text,))[0] if text else text


def _nested(groups: dict[int, tuple[int, str]], level: int, row: int, text: str) -> dict:
    """The groups over a row once a group row of a level names its group, ending those inside."""
    if not text:
        return groups
    return {**{at: named for at, named in groups.items() if at < level}, level: (row, text)}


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
    letters = {column.letter for column in labels}
    # The group named at each level over the current row, with the row naming it.
    groups: dict[int, tuple[int, str]] = {}
    divided: dict[str, str] = {}
    inner = 1
    found = []
    for row in order:
        if row in layout.headings:
            heading = layout.headings[row]
            if row in table.group_rows:
                text = " ".join(
                    without_marks(table, heading[letter])
                    for letter in sorted(heading, key=column_index_from_string)
                )
                groups = _nested(groups, table.group_rows[row], row, text)
                inner = table.group_rows[row]
                # A heading over parts of another column ends where its own column goes on.
                over_parts = {at for at in parents & heading.keys() if (at, row) not in covered}
                divided = {at: heading[at] for at in over_parts}
            continue
        cells = layout.rows[row]
        over = headed[row]
        carried = {letter: layout.headings[at][letter] for letter, at in over.items()}
        if row in table.group_rows:
            text = " ".join(
                without_marks(table, cells[c.letter].text) for c in labels if c.letter in cells
            )
            groups = _nested(groups, table.group_rows[row], row, text)
            # Parts named by another column leave this one, where a new name starts something else.
            divided = {at: cells[at].text for at in parents & cells.keys()}
            inner = table.group_rows[row]
        elif any(letter in cells and cells[letter].text != divided[letter] for letter in divided):
            groups, divided = {k: v for k, v in groups.items() if k < inner}, {}
        total = row in table.total_rows
        # A heading that no label column of its rows carries names their group, with a role or not.
        hidden = [
            (at, layout.headings[at][letter])
            for letter, at in over.items()
            if (letter, at) in covered or letter not in letters
        ]
        # A group named by a later row stands inside those that earlier rows name.
        own = {(at, without_marks(table, text)) for at, text in hidden}
        path = [name for _, name in sorted({*groups.values(), *own})]
        record: dict = {
            "_row": row,
            "row_kind": "total" if total else "subtotal" if row in table.subtotal_rows else "data",
            "row_group": None if total else GROUPED.join(dict.fromkeys(path)) or None,
            "row_hidden": row in layout.hidden_rows,
            "row_unit": next((u for _, h in hidden if (u := table.measures.get(phrase(h)))), None),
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
        # A row whose labels and headings name no measure takes the kind its block states.
        record["row_unit"] = record["row_unit"] or table.row_types.get(row)
        found.append(record)
    return found


def lost_headings(table: Table) -> list[str]:
    """A fault naming the headings over rows of their own whose text no stored row carries."""
    layout = table.layout
    found = records(table)
    names = ["row_group", *(column.name for column in table.columns if column.kind == "label")]
    said = phrase(" | ".join(str(record[name] or "") for record in found for name in names))
    order = sorted([*layout.rows, *layout.headings])
    # A heading straight above another heading has no rows of its own, so it names no group.
    owning = [
        row
        for row, below in itertools.pairwise(order)
        if row in layout.headings and below in layout.rows
    ]
    lost = [
        f"{letter}{row} '{without_marks(table, text)}'"
        for row in owning
        for letter, text in layout.headings[row].items()
        if (words := phrase(without_marks(table, text) or "")) and words not in said
    ]
    if not lost:
        return []
    return [
        (
            f"Headings {', '.join(lost[:5])} name no row of {layout.cell_range}: give each "
            "heading over rows its group role, at the level that sets it over the groups inside it."
        )
    ]
