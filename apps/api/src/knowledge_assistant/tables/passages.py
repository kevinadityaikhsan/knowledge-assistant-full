"""Markdown tables in retrieved passages, read into typed tables that queries can join."""

import re

from knowledge_assistant.tables.structure import Column, phrase, plain, slug

SEPARATOR = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$")
DECORATION = re.compile(r"[*_`]")
MISSING = {"", "-", "–", "—"}
CURRENCY = re.compile(
    r"^(?:(?P<pre>[$€£¥]|Rp\.?|NT\$|[A-Z]{3})\s?)?(?P<core>.+?)(?:\s?(?P<post>[A-Z]{3}))?$"
)
CODE_HEADER = re.compile(r"\b(?:USD|EUR|GBP|IDR|JPY|NTD|TWD|CNY|SGD)\b|[$€£¥]|\bRp\b")
GROUPED = re.compile(r"^\d{1,3}(?:([.,])\d{3})+(?:([.,])\d+)?$")
SIMPLE = re.compile(r"^\d+(?:([.,])\d+)?$")
PERIOD = re.compile(r"\b(?:19|20)\d{2}(?:\s?[/-]\s?\d{2,4})?\b")
# First words of a row label that make the row a total.
TOTAL_WORDS = {"total", "totals", "jumlah", "all", "semua", "grand", "keseluruhan"}
# Passage tables a question's workspace holds, from the best-ranked passages first.
MAX_TABLES = 6
MAX_ROWS = 100


def cells(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def table_at(lines: list[str], index: int) -> tuple[list[str], list[list[str]], int] | None:
    """The header and rows of a pipe table starting at a line, and the line after it, or None."""
    if "|" not in lines[index] or index + 1 >= len(lines) or not SEPARATOR.match(lines[index + 1]):
        return None
    header, rows, index = cells(lines[index]), [], index + 2
    while index < len(lines) and "|" in lines[index]:
        rows.append(cells(lines[index]))
        index += 1
    return header, rows, index


def _core(text: str) -> tuple[str, bool, str]:
    """A cell's number without signs, whether parentheses make it negative, and its currency."""
    negative = text.startswith("(") and text.endswith(")")
    text = text.strip("()").rstrip("%").strip().lstrip("+")
    found = CURRENCY.match(text)
    currency = (found["pre"] or found["post"] or "") if found else ""
    return (found["core"] if found else text).replace(" ", ""), negative, currency


def _marks(core: str) -> str | None:
    """The decimal mark a number shows unambiguously, '.' or ',', or None when it shows neither."""
    if "." in core and "," in core:
        return core[max(core.rfind("."), core.rfind(","))]
    grouped = GROUPED.match(core)
    if grouped:
        # Two or more groups such as 1.234.567 can only be thousands.
        many = core.count(grouped[1]) > 1 and not grouped[2]
        return {".": ",", ",": "."}[grouped[1]] if many else None
    simple = SIMPLE.match(core)
    return simple[1] if simple and simple[1] else None


def _number(core: str, mark: str) -> float | None:
    if not (GROUPED.match(core) or SIMPLE.match(core)):
        return None
    thousands = "," if mark == "." else "."
    return float(core.replace(thousands, "").replace(mark, "."))


def _column_type(header: str, shown: list[str]) -> tuple[str, str]:
    if "%" in header or any(text.endswith("%") for text in shown):
        return "percent", ""
    codes = {_core(text)[2] for text in shown if text not in MISSING} - {""}
    code = CODE_HEADER.search(header)
    if codes or code:
        return "amount", (codes.pop() if len(codes) == 1 else code[0] if code else "")
    return "measure", ""


def _title(lines: list[str], index: int, section: str | None) -> str:
    for line in reversed(lines[:index]):
        if found := HEADING.match(line):
            return plain(DECORATION.sub("", found[1]))
    return plain(section or "")


def read(header: list[str], rows: list[list[str]]) -> tuple[list[Column], list[dict]] | None:
    """A Markdown table's typed columns and stored rows, or None when it holds no clean numbers."""
    width = len(header)
    grid = [
        [DECORATION.sub("", cell).strip() for cell in (row + [""] * width)[:width]] for row in rows
    ]
    grid = [row for row in grid if any(row)][:MAX_ROWS]
    if width < 2 or not grid:
        return None
    marks = {_marks(_core(row[at])[0]) for row in grid for at in range(1, width)} - {None}
    if len(marks) > 1:
        return None
    mark = marks.pop() if marks else "."
    columns, seen, numeric = [], {"_row"}, {}
    for at, name in enumerate(header):
        text = plain(DECORATION.sub("", name)) or f"Column {at + 1}"
        column_name = slug(text) or f"column_{at + 1}"
        while column_name in seen or column_name.endswith("_shown"):
            column_name = f"{column_name}_{at + 1}"
        seen.add(column_name)
        shown = [row[at] for row in grid]
        values = [None if cell in MISSING else _number(_core(cell)[0], mark) for cell in shown]
        clean = (
            at > 0
            and any(v is not None for v in values)
            and all(v is not None or cell in MISSING for v, cell in zip(values, shown, strict=True))
        )
        period = PERIOD.search(text)
        if clean:
            kind, unit = _column_type(text, shown)
            label = re.sub(r"\s*\(\s*%\s*\)", "", text).strip() or text
            numeric[at] = [
                None if v is None else -v if _core(cell)[1] else v
                for v, cell in zip(values, shown, strict=True)
            ]
            columns.append(
                Column("", column_name, text, kind, label, unit, period[0] if period else "")
            )
        else:
            periods = at == 0 and all(PERIOD.fullmatch(cell) for cell in shown if cell)
            kind = "period" if periods else "category" if at == 0 else "text"
            columns.append(Column("", column_name, text, kind, text))
    if not numeric:
        return None
    found = []
    for number, row in enumerate(grid, 1):
        words = phrase(row[0]).split()
        record: dict = {
            "_row": number,
            "row_kind": "total" if words and words[0] in TOTAL_WORDS else "data",
            "row_group": None,
            "row_hidden": False,
            "row_unit": None,
        }
        for at, column in enumerate(columns):
            if at in numeric:
                record[column.name] = numeric[at][number - 1]
                record[f"{column.name}_shown"] = None if row[at] in MISSING else row[at]
            else:
                record[column.name] = row[at] or None
        found.append(record)
    return columns, found


def passage_tables(sources: list[dict]) -> list[dict]:
    """The Markdown tables of passages as `p1`, `p2` ..., each with its passage's source number."""
    tables: list[dict] = []
    for number, source in enumerate(sources, 1):
        if source.get("worksheet") or not source.get("text"):
            continue
        lines = source["text"].splitlines()
        index = 0
        while index < len(lines) and len(tables) < MAX_TABLES:
            found = table_at(lines, index)
            if found is None:
                index += 1
                continue
            read_table = read(found[0], found[1])
            if read_table:
                alias = f"p{len(tables) + 1}"
                tables.append(
                    {
                        "alias": alias,
                        "source": number,
                        "document_id": source["document_id"],
                        "filename": source["filename"],
                        "page": source.get("page_start"),
                        "title": _title(lines, index, source.get("section")),
                        "columns": read_table[0],
                        "rows": read_table[1],
                    }
                )
            index = found[2]
    return tables
